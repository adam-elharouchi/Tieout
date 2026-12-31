"""Make a month, check its trips, post the invoices, load the bank files and match payments.

Run with: python -m tieout.run --seed 7
Leftover payments wait in the queue for a person.
--baseline compares the month with both baselines and saves the result for the scorecard (§8.5).
"""

import argparse
import calendar
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import psycopg

from tieout import config
from tieout.bank import load_bank_file
from tieout.billing import Invoice, bill_fixed_trips, bill_month
from tieout.corrections import queue_corrections, save_corrections
from tieout.files import read_corrections, read_opening_invoices, read_routes, read_trips
from tieout.generator.create import create_month
from tieout.handoff import Checked, Result, check_trips, corrected
from tieout.ledger.invariants import Totals, totals
from tieout.ledger.posting import post_invoice, post_opening_invoice
from tieout.matching.suggest import use_saved_answers
from tieout.money import dollars
from tieout.records import Correction, Route, Trip
from tieout.review import match_new_payments

RULES = {
    2: "rule 2: number fits, but something is off",
    3: "rule 3: one invoice for that amount",
    4: "rule 4: several invoices add up",
    5: "rule 5: the AI's turn",
    6: "rule 6: a person decides alone",
}


@dataclass(frozen=True)
class Billed:
    checked: list[Checked]
    regular: list[Invoice]
    extra: list[Invoice]
    late_fixes: list[Correction]  # to trips that are already on an invoice


def check_and_bill(
    trips: list[Trip], routes: list[Route], corrections: list[Correction], month: date
) -> Billed:
    known = {r.id for r in routes}
    sent = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    checked = check_trips(trips, known, month)
    regular = bill_month(checked, routes, month, sent)

    held = {c.trip.id: c.trip for c in checked if c.result == Result.HOLD}
    settled = {(c.trip.route_id, c.trip.service_date) for c in checked if c.result != Result.HOLD}
    fixes: dict[str, list[Correction]] = defaultdict(list)
    late = []
    for c in corrections:
        if c.trip_id in held:
            fixes[c.trip_id].append(c)
        else:
            late.append(c)
    fixed = check_trips(
        [corrected(held[i], found) for i, found in fixes.items()], known, month, settled
    )
    fixed_on = max((c.corrected_on for found in fixes.values() for c in found), default=sent)
    return Billed(checked, regular, bill_fixed_trips(fixed, routes, month, fixed_on), late)


def copy_id(conn: psycopg.Connection, name: str) -> int:
    row = conn.execute("SELECT id FROM copies WHERE name = %s", (name,)).fetchone()
    assert row is not None
    return row[0]


def book(conn: psycopg.Connection, copy: int, folder: Path, billed: Billed) -> str:
    """Post the month in the order it happened (§2). Returns a report."""
    with conn.transaction():
        for i in read_opening_invoices(folder):
            post_opening_invoice(conn, copy, i.id, i.customer_id, i.invoice_date, i.amount_cents)
        for invoice in billed.regular:
            post_invoice(conn, copy, invoice)
    save_corrections(conn, copy, read_corrections(folder))
    out = []
    for name in ("bank.csv", "bank_second_copy.csv"):
        done = load_bank_file(conn, copy, (folder / name).read_bytes())
        out.append(
            f"BANK     {name}: {done.lines} lines, {done.loaded} loaded,"
            f" {done.repeat} repeats, {done.held} held"
        )
    rules = match_new_payments(conn, copy)
    fixes = queue_corrections(conn, copy)
    out += ["", f"MATCH    {rules[1]} posted by rule 1, {rules.total() - rules[1]} in the queue"]
    out += [f"  {rules[n]:>4}  {RULES[n]}" for n in sorted(rules) if n != 1]
    out.append(f"FIXES    {fixes} late corrections with their own place in the queue")
    with conn.transaction():
        for invoice in billed.extra:
            post_invoice(conn, copy, invoice)
    ai = use_saved_answers(conn, copy)
    out.append(
        f"AI       {ai.suggested} suggested from saved answers, {ai.failed} failed the checks,"
        f" {len(ai.missing)} with no saved answer"
    )
    found = totals(conn, copy)
    owed = f"LEDGER   accounts receivable {dollars(found.receivable)}"
    return "\n".join([*out, "", owed, tie_out(found)])


def tie_out(t: Totals) -> str:
    result = f"OFF BY {dollars(t.off_by)}" if t.off_by else "TIES"
    return (
        f"RECEIVED {dollars(t.received)} = APPLIED {dollars(t.applied)}"
        f" + UNAPPLIED {dollars(t.unapplied)} · {result}"
    )


def report(billed: Billed) -> str:
    counts = Counter(c.result for c in billed.checked)
    out = [
        f"HANDOFF  {counts[Result.PASS]} pass, {counts[Result.HOLD]} held,"
        f" {counts[Result.NOT_BILLED]} not billed",
    ]
    for problem, n in Counter(p for c in billed.checked for p in c.problems).most_common():
        out.append(f"  {n:>4}  {problem}")
    for title, invoices in (("INVOICES", billed.regular), ("EXTRA INVOICES", billed.extra)):
        out += ["", f"{title}  {len(invoices)}"]
        for i in invoices:
            trips = "trip " if len(i.lines) == 1 else "trips"
            out.append(
                f"  {i.id:<15} {i.invoice_date}  {len(i.lines):>4} {trips}"
                f" {dollars(i.amount_cents):>14}"
            )
        out.append(f"  {'TOTAL':<38}{dollars(sum(i.amount_cents for i in invoices)):>14}")
    out += ["", f"{len(billed.late_fixes)} billed trips were corrected later."]
    return "\n".join(out)


@dataclass(frozen=True)
class Ran:
    copy_name: str
    summary: str
    billed: Billed
    booked: str


def run_month(seed: int, month: date) -> Ran:
    """Make a month in a new copy, and take it all the way to the ledger and the queue."""
    made = create_month(seed, month)
    folder = made.folder
    trips, routes = read_trips(folder), read_routes(folder)
    billed = check_and_bill(trips, routes, read_corrections(folder), month)
    with psycopg.connect(config.app_database_url(), autocommit=True, connect_timeout=5) as conn:
        booked = book(conn, copy_id(conn, made.copy_name), folder, billed)
    return Ran(made.copy_name, made.summary, billed, booked)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tieout.run")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--month", default="2026-10", help="default 2026-10")
    parser.add_argument("--baseline", action="store_true", help="compare it with both baselines")
    args = parser.parse_args()
    month = datetime.strptime(args.month, "%Y-%m").date()

    if args.baseline:
        from tieout.reports.scorecard import baseline  # it imports this module

        return baseline(args.seed, month)
    done = run_month(args.seed, month)
    print(f"MONTH    {done.copy_name}: {done.summary}")
    print(report(done.billed))
    print()
    print(done.booked)


if __name__ == "__main__":
    main()
