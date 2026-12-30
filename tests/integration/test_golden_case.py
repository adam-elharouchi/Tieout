"""The golden case in CLAUDE.md, from the trip log to the ledger, in real Postgres.

To see the ledger rows: pytest tests/integration/test_golden_case.py -s
"""

import csv
import shutil
from pathlib import Path

import psycopg
import pytest

from tests.golden.test_short_pay import EXPECTED, FOLDER, OCTOBER
from tests.integration.books import new_copy
from tieout import review
from tieout.files import read_corrections, read_routes, read_trips
from tieout.ledger.invariants import Totals, problems, totals
from tieout.ledger.posting import open_balance
from tieout.matching.evidence import saved_suggestions
from tieout.money import dollars
from tieout.run import book, check_and_bill

Conn = psycopg.Connection
INV = EXPECTED["invoice_id"]
Row = tuple[str, str, int, int]  # entry, account, debit, credit


def play(conn: Conn, folder: Path) -> tuple[int, int, str]:
    """Take the files through the real run. Returns the copy, the payment's item and the report."""
    c = new_copy(conn, customers=())
    with (folder / "customers.csv").open(newline="") as f:
        for x in csv.DictReader(f):
            conn.execute(
                "INSERT INTO customers VALUES (%s, %s, %s, %s)",
                (c, x["id"], x["name"], x["company"]),
            )
            for payer in (x["name"], x["bank_name"]):
                conn.execute("INSERT INTO customer_names VALUES (%s, %s, %s)", (c, payer, x["id"]))
    for r in read_routes(folder):
        conn.execute(
            "INSERT INTO routes VALUES (%s, %s, %s, %s, %s)",
            (c, r.id, r.customer_id, r.school, r.daily_rate_cents),
        )
    trips, corrections = read_trips(folder), read_corrections(folder)
    for t in trips:
        conn.execute(
            "INSERT INTO trips VALUES (%s, %s, %s, %s, %s, %s)",
            (c, t.id, t.route_id, t.bus_id, t.service_date, t.status),
        )
    billed = check_and_bill(trips, read_routes(folder), corrections, OCTOBER)
    printed = book(conn, c, folder, billed)
    [(item,)] = conn.execute("SELECT item_id FROM payments WHERE copy_id = %s", (c,)).fetchall()
    return c, item, printed


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """The golden files, with no older invoices, and the bank file sent twice."""
    shutil.copytree(FOLDER, tmp_path, dirs_exist_ok=True)
    (tmp_path / "opening_invoices.csv").write_text("id,customer_id,invoice_date,amount_cents\n")
    shutil.copy(tmp_path / "bank.csv", tmp_path / "bank_second_copy.csv")
    return tmp_path


def ledger(conn: Conn, c: int) -> list[Row]:
    return conn.execute(
        "SELECT e.kind, l.account, l.debit_cents, l.credit_cents FROM ledger_entries e"
        " JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        " WHERE e.copy_id = %s ORDER BY e.id, l.line_no",
        (c,),
    ).fetchall()


def show(title: str, rows: list[Row], found: Totals) -> None:
    print(f"\n\n{title}\n{'ENTRY':<10}{'ACCOUNT':<22}{'DEBIT':>12}{'CREDIT':>12}")
    last = ""
    for kind, account, debit, credit in rows:
        name = kind if kind != last else ""
        amounts = (dollars(x) if x else "" for x in (debit, credit))
        print(f"{name:<10}{account.replace('_', ' '):<22}" + "".join(f"{x:>12}" for x in amounts))
        last = kind
    print(
        f"RECEIVED {dollars(found.received)} = APPLIED {dollars(found.applied)}"
        f" + UNAPPLIED {dollars(found.unapplied)} · {'TIES' if not found.off_by else 'OFF'}"
        f"\nSTILL OWED {dollars(found.receivable)}"
    )


def test_short_payment_credits_1_200_and_leaves_1_600_open(app: Conn, folder: Path) -> None:
    c, item, printed = play(app, folder)
    assert "0 posted by rule 1, 1 in the queue" in printed
    assert "FIXES    0" in printed  # the credit is only on the payment
    assert open_balance(app, c, INV) == EXPECTED["invoiced_cents"]
    assert totals(app, c).unapplied == EXPECTED["paid_cents"]  # nothing posted by itself

    [(rule, s)] = saved_suggestions(app, c, item)
    [line] = s.lines
    assert rule == 2
    assert (line.invoice_id, line.cents) == (INV, EXPECTED["paid_cents"])
    assert line.credit_cents == EXPECTED["credit_cents"] == 120_000
    assert [t.trip_id for t in line.credited] == EXPECTED["credited_trips"]
    assert s.reason.endswith("1,600.00 open. The trip log doesn't support the rest.")
    for figure in ("2,800.00", "1,200.00"):
        assert figure in s.reason

    review.accept(app, c, item, 1, "clerk", s.lines, s.reason, rule)
    again = review.accept(app, c, item, 1, "clerk", s.lines, s.reason, rule)
    assert not again.saved

    rows = ledger(app, c)
    show(f"GOLDEN CASE\n{s.reason}\n", rows, totals(app, c))
    assert rows == [
        ("invoice", "accounts_receivable", 8_800_000, 0),
        ("invoice", "route_revenue", 0, 8_800_000),
        ("cash", "cash", 8_520_000, 0),
        ("cash", "unapplied_cash", 0, 8_520_000),
        ("match", "unapplied_cash", 8_520_000, 0),
        ("match", "accounts_receivable", 0, 8_520_000),
        ("credit", "billing_credits", 120_000, 0),
        ("credit", "accounts_receivable", 0, 120_000),
    ]
    assert open_balance(app, c, INV) == EXPECTED["open_cents"] == 160_000
    assert totals(app, c) == Totals(8_520_000, 8_520_000, 0, 160_000)
    assert problems(app, c) == []


def test_log_right_before_billing_needs_no_credit(app: Conn, folder: Path) -> None:
    """The three missed days never reach the invoice, and the same 1,600.00 is still disputed."""
    wrong = set(EXPECTED["credited_trips"])
    lines = (folder / "trips.csv").read_text().splitlines()
    fixed = [x.removesuffix("ran") + "missed" if x.split(",")[0] in wrong else x for x in lines]
    (folder / "trips.csv").write_text("\n".join([*fixed, ""]))
    header = (folder / "corrections.csv").read_text().splitlines()[0]
    (folder / "corrections.csv").write_text(header + "\n")

    c, item, _ = play(app, folder)
    assert open_balance(app, c, INV) == 8_680_000
    [(rule, s)] = saved_suggestions(app, c, item)
    assert [x.credit_cents for x in s.lines] == [0]
    review.accept(app, c, item, 1, "clerk", s.lines, s.reason, rule)

    rows = ledger(app, c)
    show(f"LOG RIGHT BEFORE BILLING\n{s.reason}\n", rows, totals(app, c))
    assert [kind for kind, *_ in rows[::2]] == ["invoice", "cash", "match"]
    assert open_balance(app, c, INV) == EXPECTED["open_cents"]
    assert problems(app, c) == []
