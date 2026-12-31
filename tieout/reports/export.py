"""Aging as an Excel file (I8). Pure: no database, no network."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.worksheet.worksheet import Worksheet

from tieout.reports.aging import BUCKETS, Account, OpenInvoice

MONEY = "#,##0.00_);(#,##0.00)"
DAY = "mmm d, yyyy"
HEADER = 4  # the row the column names are on
ABOUT = "Larkfield Transit, a fictional bus company. Simulated month."


def workbook(
    accounts: Sequence[Account], invoices: Sequence[OpenInvoice], receivable: int, today: date
) -> bytes:
    """Totals are written as numbers, not formulas, so every program that opens it shows them."""
    book = Workbook()
    by_customer = book.active
    assert isinstance(by_customer, Worksheet)
    by_customer.title = "Aging"
    names = ("Customer", *(f"{b} days" for b in BUCKETS), "Total", "Oldest, in days", "Flag")
    _start(by_customer, "Aging by customer", today, names)
    for row, a in enumerate(accounts, start=HEADER + 1):
        _text(by_customer.cell(row, 1), a.customer)
        for column, cents in enumerate((*a.buckets, a.total), start=2):
            _money(by_customer.cell(row, column), cents)
        by_customer.cell(row, 7, a.oldest)
        by_customer.cell(row, 8, a.flag).alignment = Alignment(indent=1)
    end = HEADER + len(accounts) + 1
    sums = [sum(a.buckets[n] for a in accounts) for n in range(len(BUCKETS))]
    total = sum(a.total for a in accounts)
    _total(by_customer, end, {n: cents for n, cents in enumerate((*sums, total), start=2)})
    by_customer.cell(end + 1, 1, "Accounts receivable in the ledger")
    _money(by_customer.cell(end + 1, 6), receivable)
    by_customer.cell(end + 2, 1, "TIES" if total == receivable else "OFF BY")
    _money(by_customer.cell(end + 2, 6), total - receivable)

    detail = book.create_sheet("Open invoices")
    _start(detail, "Open invoices", today, ("Customer", "Invoice", "Date", "Days", "Still owes"))
    for row, i in enumerate(invoices, start=HEADER + 1):
        _text(detail.cell(row, 1), i.customer)
        _text(detail.cell(row, 2), i.id)
        detail.cell(row, 3, i.invoice_date).number_format = DAY
        detail.cell(row, 4, (today - i.invoice_date).days)
        _money(detail.cell(row, 5), i.cents)
    _total(detail, HEADER + len(invoices) + 1, {5: sum(i.cents for i in invoices)})

    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _start(sheet: Worksheet, title: str, today: date, names: Sequence[str]) -> None:
    sheet.cell(1, 1, f"{title}, {today:%b} {today.day}, {today.year}").font = Font(bold=True)
    sheet.cell(2, 1, ABOUT)
    for column, name in enumerate(names, start=1):
        cell = sheet.cell(HEADER, column, name)
        cell.font = Font(bold=True)
        cell.border = Border(bottom=Side("thin"))
        number = name.endswith("days") or name in ("Total", "Date", "Days", "Still owes")
        cell.alignment = Alignment(horizontal="right" if number else "left", indent=name == "Flag")
        sheet.column_dimensions[cell.column_letter].width = 34 if column == 1 else 17
    sheet.freeze_panes = sheet.cell(HEADER + 1, 2)


def _text(cell: Cell, value: str) -> None:
    """Text from outside the company stays text, even when it starts with = (CLAUDE.md)."""
    cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell.data_type = "s"
    cell.quotePrefix = True  # it stays text even if someone edits the cell


def _money(cell: Cell, cents: int) -> None:
    cell.value = Decimal(cents) / 100
    cell.number_format = MONEY


def _total(sheet: Worksheet, row: int, amounts: dict[int, int]) -> None:
    sheet.cell(row, 1, "Total")
    for column, cents in amounts.items():
        _money(sheet.cell(row, column), cents)
    for column in range(1, max(amounts) + 1):
        cell = sheet.cell(row, column)
        cell.font = Font(bold=True)
        cell.border = Border(top=Side("thin"), bottom=Side("double"))
