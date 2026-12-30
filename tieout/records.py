"""The records that the generator, the handoff check and billing share."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Route:
    id: str
    customer_id: str
    school: str
    daily_rate_cents: int


@dataclass(frozen=True)
class Trip:
    id: str
    route_id: str | None
    bus_id: str | None
    service_date: date | None
    status: str | None


@dataclass(frozen=True)
class Correction:
    trip_id: str
    route_id: str | None
    bus_id: str | None
    service_date: date | None
    status: str | None
    reason: str
    corrected_by: str
    corrected_on: date


@dataclass(frozen=True)
class OpeningInvoice:
    id: str
    customer_id: str
    invoice_date: date
    amount_cents: int
