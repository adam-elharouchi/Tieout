"""Make a month, check its trips and print the invoices.

Run with: python -m tieout.run --seed 7
Matching and posting join in Session 3.
"""

import argparse
import calendar
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from tieout.billing import Invoice, bill_fixed_trips, bill_month
from tieout.files import read_corrections, read_routes, read_trips
from tieout.generator.create import create_month
from tieout.handoff import Checked, Result, check_trips, corrected
from tieout.records import Correction, Route, Trip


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


def dollars(cents: int) -> str:
    text = f"{abs(cents) // 100:,}.{abs(cents) % 100:02}"
    return f"({text})" if cents < 0 else text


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
    out += ["", f"{len(billed.late_fixes)} billed trips were corrected later (Session 3)."]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tieout.run")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--month", default="2026-10", help="default 2026-10")
    args = parser.parse_args()
    month = datetime.strptime(args.month, "%Y-%m").date()

    made = create_month(args.seed, month)
    print(f"MONTH    {made.copy_name}: {made.summary}")
    folder = made.folder
    trips, routes = read_trips(folder), read_routes(folder)
    print(report(check_and_bill(trips, routes, read_corrections(folder), month)))


if __name__ == "__main__":
    main()
