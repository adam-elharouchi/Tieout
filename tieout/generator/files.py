"""Turn a month into bytes. No clock times and no machine-specific line endings."""

import csv
import io
from collections.abc import Iterable, Sequence
from dataclasses import astuple, fields
from datetime import date
from typing import Any

from tieout.generator.month import (
    BankLine,
    Correction,
    Customer,
    Match,
    Month,
    OpeningInvoice,
    PlantedError,
    Route,
    Trip,
)  # fmt: skip


def _cell(value: object) -> str:
    if value is None:
        return ""
    return value.isoformat() if isinstance(value, date) else str(value)


def _csv(row_type: type, rows: Sequence[Any]) -> bytes:
    return _table([f.name for f in fields(row_type)], (astuple(r) for r in rows))


def _table(header: Iterable[str], rows: Iterable[Iterable[object]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows([_cell(v) for v in row] for row in rows)
    return out.getvalue().encode()


def month_files(month: Month) -> dict[str, bytes]:
    """Everything Tieout may see. The answer key isn't here on purpose."""
    return {
        "customers.csv": _csv(Customer, month.customers),
        "routes.csv": _csv(Route, month.routes),
        "trips.csv": _csv(Trip, month.trips),
        "corrections.csv": _csv(Correction, month.corrections),
        "opening_invoices.csv": _csv(OpeningInvoice, month.opening_invoices),
        "bank.csv": _csv(BankLine, month.bank_file),
        "bank_second_copy.csv": _csv(BankLine, month.bank_file_second_copy),
    }


def answer_key_bytes(month: Month) -> bytes:
    """For comparing two runs. The key itself is only ever saved in the locked database schema."""
    return _csv(Match, month.matches) + _csv(PlantedError, month.planted_errors)
