"""The golden case in CLAUDE.md: $88,000 invoiced, $85,200 paid, and why.

Matching, the credit and the ledger are in tests/integration/test_golden_case.py, on the same files.
"""

import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from tieout.billing import Invoice
from tieout.files import read_corrections, read_routes, read_trips
from tieout.handoff import Result, corrected
from tieout.run import Billed, check_and_bill

FOLDER = Path(__file__).parent / "short_pay"
OCTOBER = date(2026, 10, 1)
EXPECTED: dict[str, Any] = json.loads((FOLDER / "expected.json").read_text())


def bill(log_right_before_billing: bool) -> Billed:
    trips, corrections = read_trips(FOLDER), read_corrections(FOLDER)
    if log_right_before_billing:
        trips = [corrected(t, [c for c in corrections if c.trip_id == t.id]) for t in trips]
        corrections = []
    return check_and_bill(trips, read_routes(FOLDER), corrections, OCTOBER)


def only_invoice(billed: Billed) -> Invoice:
    [invoice] = billed.regular
    assert invoice.id == EXPECTED["invoice_id"]
    assert billed.extra == []
    return invoice


def test_log_corrected_late_bills_88_000() -> None:
    billed = bill(log_right_before_billing=False)
    invoice = only_invoice(billed)
    assert invoice.amount_cents == 10 * 22 * 40_000 == EXPECTED["invoiced_cents"] == 8_800_000

    # The three missed days are on the invoice, and wait there for a credit.
    assert [c.trip_id for c in billed.late_fixes] == EXPECTED["credited_trips"]
    credited = [x for x in invoice.lines if x.trip_id in EXPECTED["credited_trips"]]
    assert {x.route_id for x in credited} == {"R007"}
    assert sum(x.amount_cents for x in credited) == EXPECTED["credit_cents"] == 120_000


def test_log_right_before_billing_bills_86_800() -> None:
    billed = bill(log_right_before_billing=True)
    invoice = only_invoice(billed)
    key = "invoiced_if_log_was_right_before_billing_cents"
    assert invoice.amount_cents == EXPECTED[key] == 8_680_000

    # The handoff check stopped them, so they never reach the invoice.
    assert Counter(c.result for c in billed.checked) == {Result.PASS: 217, Result.NOT_BILLED: 3}
    assert not {x.trip_id for x in invoice.lines} & set(EXPECTED["credited_trips"])


def test_the_expected_amounts_add_up() -> None:
    with (FOLDER / "bank.csv").open(newline="") as f:
        [payment] = csv.DictReader(f)
    e = EXPECTED
    assert int(payment["amount_cents"]) == e["paid_cents"]
    assert e["invoiced_cents"] - e["paid_cents"] == e["short_cents"] == 280_000
    assert e["short_cents"] - e["credit_cents"] == e["open_cents"] == 160_000
    assert sum(e["open_because"].values()) == e["open_cents"]
