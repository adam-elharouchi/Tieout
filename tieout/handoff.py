"""The check between Operations and billing (DESIGN.md §3). Pure: no database, no network."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum

from tieout.records import Correction, Trip


class Result(StrEnum):
    PASS = "pass"
    HOLD = "hold"
    NOT_BILLED = "not billed"
    REJECTED = "rejected"


class Problem(StrEnum):
    """Why a trip is held, and what Operations should fix."""

    MISSING_ROUTE = "Route is missing. Add the route."
    MISSING_BUS = "Bus is missing. Add the bus."
    MISSING_DATE = "Date is missing. Add the date."
    MISSING_STATUS = "Status is missing. Say whether the trip ran."
    UNKNOWN_ROUTE = "Route isn't on any contract. Check the route number."
    OUTSIDE_MONTH = "Date is outside the billing month. Check the date."
    SECOND_COPY = "This route already has a trip that day. Was it another day or route?"


@dataclass(frozen=True)
class Checked:
    trip: Trip
    result: Result
    problems: tuple[Problem, ...] = ()


def corrected(trip: Trip, corrections: Iterable[Correction]) -> Trip:
    """The trip with its corrections applied, given oldest first. The original isn't touched."""
    for c in corrections:
        if c.trip_id != trip.id:
            raise ValueError(f"Correction for {c.trip_id} can't be applied to {trip.id}.")
        trip = replace(
            trip,
            route_id=c.route_id or trip.route_id,
            bus_id=c.bus_id or trip.bus_id,
            service_date=c.service_date or trip.service_date,
            status=c.status or trip.status,
        )
    return trip


def check_trips(
    trips: Iterable[Trip],
    known_routes: Collection[str],
    month: date,
    already_used: Collection[tuple[str, date]] = (),
) -> list[Checked]:
    """Check each trip on its own, in ID order. One bad trip never holds another.

    already_used lists the route days that earlier invoices covered, so a trip fixed later
    can't bill the same day again.
    """
    used = set(already_used)
    found = []
    for trip in sorted(trips, key=lambda t: t.id):
        if trip.status == "not_real":  # only Operations can set this
            found.append(Checked(trip, Result.REJECTED))
            continue
        problems = _problems(trip, known_routes, month)
        if not problems and trip.route_id and trip.service_date:
            route_day = (trip.route_id, trip.service_date)
            if route_day in used:
                problems.append(Problem.SECOND_COPY)
            used.add(route_day)
        if problems:
            found.append(Checked(trip, Result.HOLD, tuple(problems)))
        else:
            ran = trip.status == "ran"
            found.append(Checked(trip, Result.PASS if ran else Result.NOT_BILLED))
    return found


def _problems(trip: Trip, known_routes: Collection[str], month: date) -> list[Problem]:
    found = []
    if not trip.route_id:
        found.append(Problem.MISSING_ROUTE)
    elif trip.route_id not in known_routes:
        found.append(Problem.UNKNOWN_ROUTE)
    if not trip.bus_id:
        found.append(Problem.MISSING_BUS)
    if trip.service_date is None:
        found.append(Problem.MISSING_DATE)
    elif (trip.service_date.year, trip.service_date.month) != (month.year, month.month):
        found.append(Problem.OUTSIDE_MONTH)
    if not trip.status:
        found.append(Problem.MISSING_STATUS)
    return found
