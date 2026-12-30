"""One test for each rule in DESIGN.md §3."""

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date

import pytest

from tieout.generator.month import generate
from tieout.handoff import Checked, Problem, Result, check_trips, corrected
from tieout.records import Correction, Trip

OCTOBER = date(2026, 10, 1)
GOOD = Trip("T1", "R001", "BUS-001", date(2026, 10, 13), "ran")


def check(*trips: Trip) -> list[Checked]:
    return check_trips(trips, {"R001", "R002"}, OCTOBER)


def fix(trip_id: str, **values: object) -> Correction:
    blank = Correction(trip_id, None, None, None, None, "why", "ops-1", date(2026, 11, 20))
    return replace(blank, **values)


def test_complete_trip_that_ran_passes() -> None:
    assert check(GOOD) == [Checked(GOOD, Result.PASS)]


def test_missed_trip_is_not_billed() -> None:
    assert check(replace(GOOD, status="missed"))[0].result == Result.NOT_BILLED


@pytest.mark.parametrize(
    ("field", "problem"),
    [
        ("route_id", Problem.MISSING_ROUTE),
        ("bus_id", Problem.MISSING_BUS),
        ("service_date", Problem.MISSING_DATE),
        ("status", Problem.MISSING_STATUS),
    ],
)
def test_missing_field_is_held_and_named(field: str, problem: Problem) -> None:
    trip = replace(GOOD, **{field: None})
    assert check(trip) == [Checked(trip, Result.HOLD, (problem,))]


def test_unknown_route_is_held() -> None:
    assert check(replace(GOOD, route_id="R999"))[0].problems == (Problem.UNKNOWN_ROUTE,)


@pytest.mark.parametrize("day", [date(2026, 9, 30), date(2026, 11, 1), date(2025, 10, 13)])
def test_date_outside_the_month_is_held(day: date) -> None:
    assert check(replace(GOOD, service_date=day))[0].problems == (Problem.OUTSIDE_MONTH,)


def test_first_copy_passes_and_second_is_held() -> None:
    first, second = check(replace(GOOD, id="T2"), GOOD)
    assert (first.trip.id, first.result) == ("T1", Result.PASS)
    assert (second.trip.id, second.problems) == ("T2", (Problem.SECOND_COPY,))


def test_a_held_trip_does_not_use_up_its_day() -> None:
    held, good = check(replace(GOOD, bus_id=None), replace(GOOD, id="T2"))
    assert (held.result, good.result) == (Result.HOLD, Result.PASS)


def test_every_problem_is_listed() -> None:
    trip = replace(GOOD, route_id="R999", bus_id=None)
    assert check(trip)[0].problems == (Problem.UNKNOWN_ROUTE, Problem.MISSING_BUS)


def test_one_bad_trip_holds_only_its_own_line() -> None:
    good = [replace(GOOD, id=f"T{d:02}", service_date=date(2026, 10, d)) for d in range(1, 22)]
    bad = replace(GOOD, id="T99", route_id=None)
    assert Counter(c.result for c in check(*good, bad)) == {Result.PASS: 21, Result.HOLD: 1}


def test_only_operations_can_reject() -> None:
    copy = replace(GOOD, id="T2")
    assert check(GOOD, copy)[1].result == Result.HOLD
    rejected = corrected(copy, [fix("T2", status="not_real")])
    assert check(GOOD, rejected)[1].result == Result.REJECTED


def test_corrected_trip_passes_and_the_original_is_unchanged() -> None:
    original = replace(GOOD, route_id=None)
    fixed = corrected(original, [fix("T1", route_id="R002"), fix("T1", route_id="R001")])
    assert fixed == GOOD  # the latest correction wins
    assert original.route_id is None


def test_correction_for_another_trip_is_refused() -> None:
    with pytest.raises(ValueError, match="T2"):
        corrected(GOOD, [fix("T2", status="missed")])


def test_fixed_trip_cannot_bill_a_day_an_earlier_invoice_covered() -> None:
    [checked] = check_trips([GOOD], {"R001"}, OCTOBER, {("R001", date(2026, 10, 13))})
    assert checked.problems == (Problem.SECOND_COPY,)


@pytest.mark.parametrize("seed", [7, 11, 23])
def test_catches_exactly_the_planted_trips(seed: int) -> None:
    month = generate(seed, OCTOBER)
    routes = {r.id for r in month.routes}
    kinds = {"missing_field", "duplicate_trip", "unknown_route", "date_outside_month"}
    planted = {e.subject_id for e in month.planted_errors if e.kind in kinds}
    checked = check_trips(month.trips, routes, OCTOBER)
    assert {c.trip.id for c in checked if c.result == Result.HOLD} == planted

    # Operations fixes them all, so nothing is left on its list.
    fixes = defaultdict(list)
    for c in month.corrections:
        if c.trip_id in planted:
            fixes[c.trip_id].append(c)
    after = check_trips([corrected(t, fixes[t.id]) for t in month.trips], routes, OCTOBER)
    results = Counter(c.result for c in after)
    assert (results[Result.HOLD], results[Result.REJECTED]) == (0, 24)
