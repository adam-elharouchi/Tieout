"""Trips and contract rates into invoices (DESIGN.md §3.2). Pure: no database, no network."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date

from tieout.handoff import Checked, Result
from tieout.records import Route


@dataclass(frozen=True)
class InvoiceLine:
    trip_id: str
    route_id: str
    service_date: date
    amount_cents: int


@dataclass(frozen=True)
class Invoice:
    id: str
    customer_id: str
    invoice_date: date
    lines: tuple[InvoiceLine, ...]

    @property
    def amount_cents(self) -> int:
        return sum(line.amount_cents for line in self.lines)


def invoice_id(month: date, customer_id: str, school_no: int) -> str:
    """School numbers count from 1, in alphabetical order of the customer's schools."""
    return f"INV-{month:%y%m}-{customer_id}-{school_no}"


def invoice_numbers(routes: Iterable[Route], month: date) -> dict[str, str]:
    """The regular invoice that each route's trips go on."""
    routes = list(routes)
    schools: dict[str, set[str]] = defaultdict(set)
    for r in routes:
        schools[r.customer_id].add(r.school)
    return {
        r.id: invoice_id(month, r.customer_id, sorted(schools[r.customer_id]).index(r.school) + 1)
        for r in routes
    }


def bill_month(
    checked: Iterable[Checked], routes: Iterable[Route], month: date, sent: date
) -> list[Invoice]:
    """One invoice for each customer and school, from the trips that passed."""
    contracts = {r.id: r for r in routes}
    numbers = invoice_numbers(contracts.values(), month)
    return _bill(checked, contracts, sent, lambda r: numbers[r.id])


def bill_fixed_trips(
    checked: Iterable[Checked], routes: Iterable[Route], month: date, sent: date
) -> list[Invoice]:
    """One extra invoice for each customer, for trips fixed after the regular ones went out."""
    contracts = {r.id: r for r in routes}
    return _bill(checked, contracts, sent, lambda r: f"INV-{month:%y%m}-{r.customer_id}-X")


def _bill(
    checked: Iterable[Checked],
    contracts: dict[str, Route],
    sent: date,
    number: Callable[[Route], str],
) -> list[Invoice]:
    lines: dict[tuple[str, str], list[InvoiceLine]] = defaultdict(list)
    for c in checked:
        if c.result != Result.PASS:
            continue
        trip = c.trip
        assert trip.route_id and trip.service_date  # the handoff check made sure
        route = contracts[trip.route_id]
        lines[number(route), route.customer_id].append(
            InvoiceLine(trip.id, route.id, trip.service_date, route.daily_rate_cents)
        )
    return [
        Invoice(name, customer, sent, tuple(sorted(found, key=lambda x: x.trip_id)))
        for (name, customer), found in sorted(lines.items())
    ]
