"""Read a month's files."""

import csv
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from tieout.records import Correction, OpeningInvoice, Route, Trip


def _rows(path: Path) -> Iterator[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def _day(text: str) -> date | None:
    return date.fromisoformat(text) if text else None


def read_routes(folder: Path) -> list[Route]:
    return [
        Route(r["id"], r["customer_id"], r["school"], int(r["daily_rate_cents"]))
        for r in _rows(folder / "routes.csv")
    ]


def read_trips(folder: Path) -> list[Trip]:
    return [
        Trip(
            r["id"],
            r["route_id"] or None,
            r["bus_id"] or None,
            _day(r["service_date"]),
            r["status"] or None,
        )
        for r in _rows(folder / "trips.csv")
    ]


def read_corrections(folder: Path) -> list[Correction]:
    """Oldest first."""
    return [
        Correction(
            r["trip_id"],
            r["route_id"] or None,
            r["bus_id"] or None,
            _day(r["service_date"]),
            r["status"] or None,
            r["reason"],
            r["corrected_by"],
            date.fromisoformat(r["corrected_on"]),
        )
        for r in _rows(folder / "corrections.csv")
    ]


def read_opening_invoices(folder: Path) -> list[OpeningInvoice]:
    return [
        OpeningInvoice(
            r["id"],
            r["customer_id"],
            date.fromisoformat(r["invoice_date"]),
            int(r["amount_cents"]),
        )
        for r in _rows(folder / "opening_invoices.csv")
    ]
