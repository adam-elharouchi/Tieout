from datetime import date
from pathlib import Path

import pytest

from tieout.billing import Invoice, bill_fixed_trips, bill_month
from tieout.files import read_corrections, read_routes, read_trips
from tieout.generator.files import month_files
from tieout.generator.month import Month, generate
from tieout.handoff import Checked, Problem, Result
from tieout.money import dollars
from tieout.records import Route, Trip
from tieout.run import Billed, check_and_bill, report

OCTOBER = date(2026, 10, 1)
SENT = date(2026, 10, 31)
ROUTES = [
    Route("R1", "C1", "Mill", 40_000),
    Route("R2", "C1", "Elm", 35_050),
    Route("R3", "C2", "Mill", 50_000),
]


def ran(trip_id: str, route: str, day: int, result: Result = Result.PASS) -> Checked:
    problems = (Problem.SECOND_COPY,) if result == Result.HOLD else ()
    return Checked(Trip(trip_id, route, "B1", OCTOBER.replace(day=day), "ran"), result, problems)


def amounts(invoices: list[Invoice]) -> dict[str, int]:
    return {i.id: i.amount_cents for i in invoices}


def test_one_invoice_for_each_customer_and_school() -> None:
    checked = [ran("T1", "R1", 1), ran("T2", "R1", 2), ran("T3", "R2", 1), ran("T4", "R3", 1)]
    invoices = bill_month(checked, ROUTES, OCTOBER, SENT)
    assert amounts(invoices) == {
        "INV-2610-C1-1": 35_050,  # Elm comes before Mill
        "INV-2610-C1-2": 80_000,
        "INV-2610-C2-1": 50_000,
    }
    assert all(isinstance(line.amount_cents, int) for i in invoices for line in i.lines)


def test_only_passed_trips_are_billed() -> None:
    others = [ran(f"T{n}", "R1", n, r) for n, r in enumerate(Result, 1) if r != Result.PASS]
    invoices = bill_month([*others, ran("T9", "R1", 9)], ROUTES, OCTOBER, SENT)
    assert [line.trip_id for i in invoices for line in i.lines] == ["T9"]


def test_invoice_numbers_do_not_shift_when_a_school_has_nothing_to_bill() -> None:
    assert amounts(bill_month([ran("T1", "R1", 1)], ROUTES, OCTOBER, SENT)) == {
        "INV-2610-C1-2": 40_000
    }


def test_fixed_trips_share_one_extra_invoice_per_customer() -> None:
    checked = [ran("T1", "R1", 1), ran("T2", "R2", 1), ran("T3", "R3", 1)]
    assert amounts(bill_fixed_trips(checked, ROUTES, OCTOBER, SENT)) == {
        "INV-2610-C1-X": 75_050,
        "INV-2610-C2-X": 50_000,
    }


@pytest.mark.parametrize(
    ("cents", "text"), [(8_800_000, "88,000.00"), (5, "0.05"), (-119_500, "(1,195.00)")]
)
def test_dollars(cents: int, text: str) -> None:
    assert dollars(cents) == text


@pytest.fixture(scope="module", params=[7, 11, 23])
def whole_month(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> tuple[Month, Billed]:
    """Through the files, the way the run command does it."""
    month = generate(request.param, OCTOBER)
    folder: Path = tmp_path_factory.mktemp("month")
    for name, content in month_files(month).items():
        (folder / name).write_bytes(content)
    assert read_trips(folder) == list(month.trips)
    billed = check_and_bill(
        read_trips(folder), read_routes(folder), read_corrections(folder), OCTOBER
    )
    return month, billed


def test_invoices_equal_what_the_answer_key_expects(whole_month: tuple[Month, Billed]) -> None:
    month, billed = whole_month
    expected = amounts(billed.regular)
    assert len(expected) == 111
    assert expected["INV-2610-C01-1"] == 8_800_000
    partial = {
        e.subject_id for e in month.planted_errors if e.kind in ("short_payment", "vague_note")
    }
    paid_in_full = [m for m in month.matches if m.bank_ref not in partial]
    assert len(paid_in_full) == 100 - 6 + 6  # 4 payments cover 10 invoices between them
    assert all(expected[m.invoice_id] == m.amount_cents for m in paid_in_full)


def test_every_real_trip_is_billed_exactly_once(whole_month: tuple[Month, Billed]) -> None:
    month, billed = whole_month
    lines = [line for i in billed.regular + billed.extra for line in i.lines]
    days = {(line.route_id, line.service_date) for line in lines}
    assert len(days) == len(lines)
    missed = sum(t.status == "missed" for t in month.trips)
    assert len(lines) == len(month.routes) * 22 - missed
    assert len({i.customer_id for i in billed.extra}) == len(billed.extra)


def test_late_corrections_wait_for_session_3(whole_month: tuple[Month, Billed]) -> None:
    month, billed = whole_month
    late = {e.subject_id for e in month.planted_errors if e.kind == "late_correction"}
    trips = {c.trip_id for c in billed.late_fixes}
    touched = {i.id for i in billed.regular if trips & {line.trip_id for line in i.lines}}
    assert touched == late


def test_same_input_prints_the_same_report(whole_month: tuple[Month, Billed]) -> None:
    month, billed = whole_month
    again = check_and_bill(list(month.trips), list(month.routes), list(month.corrections), OCTOBER)
    assert report(again) == report(billed)
