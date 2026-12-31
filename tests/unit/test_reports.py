"""Aging and the scorecard (DESIGN.md §8.3 to §8.5)."""

import subprocess
import sys
from dataclasses import replace
from datetime import date, timedelta

import pytest

from tieout.generator.month import BankLine, Match, Month, generate
from tieout.records import Correction, OpeningInvoice, Route, Trip
from tieout.reports.aging import OpenInvoice, age, bucket
from tieout.reports.scorecard import Compared, compare, saved
from tieout.run import check_and_bill

TODAY = date(2026, 12, 28)
OCTOBER = date(2026, 10, 1)


def owed(days: int, cents: int = 100, customer: str = "C1") -> OpenInvoice:
    return OpenInvoice(f"INV-{days}", customer, customer, TODAY - timedelta(days), cents)


@pytest.mark.parametrize(
    ("days", "place"), [(0, 0), (30, 0), (31, 1), (60, 1), (61, 2), (90, 2), (91, 3), (400, 3)]
)
def test_each_day_falls_in_one_bucket(days: int, place: int) -> None:
    assert bucket(days) == place


@pytest.mark.parametrize(
    ("days", "flag"),
    [(44, ""), (45, "nearing 60 days"), (60, "nearing 60 days"), (61, "over 60 days")],
)
def test_the_flag_changes_on_day_45_and_day_61(days: int, flag: str) -> None:
    [account] = age([owed(days)], TODAY)
    assert account.flag == flag


def test_the_designs_two_examples() -> None:
    fairmont = OpenInvoice("A", "C1", "Fairmont", date(2026, 10, 31), 100)
    reissued = OpenInvoice("B", "C2", "Alder", date(2026, 11, 20), 100)
    assert [a.oldest for a in age([fairmont, reissued], TODAY)] == [58, 38]


def test_the_oldest_invoice_decides_the_flag_and_totals_add_up() -> None:
    accounts = age([owed(10, 500), owed(50, 700), owed(95, 40, "C2")], TODAY)
    assert [(a.customer, a.buckets, a.total) for a in accounts] == [
        ("C2", (0, 0, 0, 40), 40),
        ("C1", (500, 700, 0, 0), 1200),
    ]
    assert accounts[1].flag == "nearing 60 days"


# The baselines

FIX = Correction("", None, None, None, None, "Fixed", "ops-1", date(2026, 11, 20))


def small_month() -> Month:
    """One school with one 100.00 route, 5 good days, and one of each kind of bad trip."""
    days = [Trip(f"T{n}", "R1", "B1", date(2026, 10, n), "ran") for n in range(1, 6)]
    bad = [
        replace(days[0], id="T6"),  # a copy
        Trip("T7", "R1", None, date(2026, 10, 7), "ran"),
        Trip("T8", "R1", "B1", date(2026, 10, 8), None),
        Trip("T9", "R999", "B1", date(2026, 10, 9), "ran"),
    ]
    return Month(
        customers=(),
        routes=(Route("R1", "C1", "Mill", 10_000),),
        trips=(*days, *bad),
        corrections=(
            replace(FIX, trip_id="T6", status="not_real"),
            replace(FIX, trip_id="T7", bus_id="B1"),
            replace(FIX, trip_id="T8", status="ran"),
            replace(FIX, trip_id="T9", route_id="R1"),
        ),
        opening_invoices=(),
        bank_file=(BankLine("P1", "C1", date(2026, 11, 10), 50_000, "INV-2610-C1-1"),),
        bank_file_second_copy=(),
        matches=(Match("P1", "INV-2610-C1-1", 50_000),),
        planted_errors=(),
    )


def compared(month: Month) -> Compared:
    trips, routes, fixes = list(month.trips), list(month.routes), list(month.corrections)
    return compare(month, check_and_bill(trips, routes, fixes, OCTOBER), OCTOBER, 1, 0)


def without(month: Month, *trips: str) -> Month:
    return replace(
        month,
        trips=tuple(t for t in month.trips if t.id not in trips),
        corrections=tuple(c for c in month.corrections if c.trip_id not in trips),
    )


def test_a_baseline_bills_a_copy_and_a_missing_bus_but_not_a_blank_status() -> None:
    found = compared(small_month())
    assert found.basic.bad_trips_billed == found.nothing.bad_trips_billed == 2  # T6 and T7
    assert found.tieout.bad_trips_billed == 0
    assert (found.complete_trips, found.trips) == (5, 9)


def test_a_day_billed_twice_needs_a_person_and_a_correction() -> None:
    basic = compared(small_month()).basic
    assert (basic.exceptions, basic.need_correction) == (1, 1)


def test_a_missing_bus_changes_the_invoice_but_the_customer_pays_it() -> None:
    basic = compared(without(small_month(), "T6")).basic
    assert (basic.bad_trips_billed, basic.exceptions, basic.need_correction) == (1, 0, 0)


def test_basic_matching_posts_a_wrong_month_and_it_counts_as_wrong() -> None:
    month = without(small_month(), "T6", "T7")
    month = replace(
        month,
        opening_invoices=(OpeningInvoice("INV-2609-C1-1", "C1", date(2026, 9, 30), 50_000),),
        bank_file=(replace(month.bank_file[0], note="INV-2609-C1-1"),),
    )
    assert (compared(month).basic.posted, compared(month).basic.wrong) == (1, 1)


def test_cycle_time_counts_from_the_invoice_date() -> None:
    found = compared(small_month())
    assert (found.days_to_pay, found.paid) == (10, 1)


@pytest.mark.parametrize("seed", [7, 11, 23])
def test_the_saved_comparisons_are_up_to_date(seed: int) -> None:
    """Tieout's own postings come from eval, so they're taken as saved here."""
    kept = saved(f"seed-{seed}-2026-10 #4")
    assert kept is not None
    month = generate(seed, OCTOBER)
    trips, routes, fixes = list(month.trips), list(month.routes), list(month.corrections)
    billed = check_and_bill(trips, routes, fixes, OCTOBER)
    assert compare(month, billed, OCTOBER, kept.tieout.posted, kept.tieout.wrong) == kept
    assert kept.tieout.wrong == 0
    assert kept.tieout.exceptions < kept.basic.exceptions < kept.nothing.exceptions == 100


def test_a_month_that_was_never_compared_has_nothing_saved() -> None:
    assert saved("seed-999-2026-10 #1") is None
    assert saved("../../secret #1") is None


def test_the_site_never_loads_the_generator_or_eval() -> None:
    code = (
        "import sys, tieout.web.app;"
        "bad = [m for m in sys.modules if m.startswith(('tieout.generator', 'tieout.eval'))];"
        "sys.exit(' '.join(bad) or 0)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
