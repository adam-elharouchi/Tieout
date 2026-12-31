"""The Excel file (I8, and customer text that looks like a formula)."""

import re
from datetime import date
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook

from tieout.reports.aging import OpenInvoice, age
from tieout.reports.export import HEADER, workbook

TODAY = date(2026, 12, 28)


def invoice(name: str = "C1", cents: int = 100, number: str = "INV-1") -> OpenInvoice:
    return OpenInvoice(number, name, name, date(2026, 10, 31), cents)


def made(*invoices: OpenInvoice, receivable: int | None = None) -> bytes:
    owed = sum(i.cents for i in invoices) if receivable is None else receivable
    return workbook(age(invoices, TODAY), invoices, owed, TODAY)


def opened(data: bytes) -> Workbook:
    return load_workbook(BytesIO(data))


@pytest.mark.parametrize(
    "name",
    [
        '=HYPERLINK("http://example.test","Click")',
        "=1+1",
        "+1+1",
        "-1+1",
        "@SUM(A1)",
        "'=1",
        "{=1}",
    ],
)
def test_text_that_looks_like_a_formula_stays_text(name: str) -> None:
    data = made(invoice(name), invoice("C2", number="=2+2"))
    book = opened(data)
    cell = next(c for c in book["Aging"]["A"] if c.value == name)
    assert cell.data_type == "s"
    assert cell.quotePrefix
    assert "=2+2" in [c.value for c in book["Open invoices"]["B"] if c.data_type == "s"]
    with ZipFile(BytesIO(data)) as files:
        sheets = [files.read(n).decode() for n in files.namelist() if "worksheets/" in n]
    assert len(sheets) == 2
    assert not any(re.search(r"<f[ >/]", s) for s in sheets)  # no formula anywhere


def test_a_character_excel_refuses_is_left_out() -> None:
    assert opened(made(invoice("Mill\x07 Road")))["Aging"].cell(HEADER + 1, 1).value == "Mill Road"


def test_amounts_are_exact_to_the_cent() -> None:
    cents = [1, 10, 29, 57, 99_999_999_999]
    data = made(*(invoice(f"C{n}", x, f"INV-{n}") for n, x in enumerate(cents)))
    sheet = opened(data)["Open invoices"]
    read = [sheet.cell(HEADER + 1 + n, 5).value for n in range(len(cents) + 1)]
    assert [round(Decimal(str(v)) * 100) for v in read] == [*cents, sum(cents)]


def test_a_total_that_does_not_match_the_ledger_says_so() -> None:
    def last_line(data: bytes) -> tuple[object, object]:
        sheet = opened(data)["Aging"]
        return sheet.cell(sheet.max_row, 1).value, sheet.cell(sheet.max_row, 6).value

    assert last_line(made(invoice(cents=500))) == ("TIES", 0)
    assert last_line(made(invoice(cents=500), receivable=300)) == ("OFF BY", 2)


def test_nobody_owing_anything_still_makes_a_file() -> None:
    assert opened(made())["Aging"].cell(HEADER + 1, 1).value == "Total"


def test_the_date_heading_sits_over_its_dates() -> None:
    heading = opened(made(invoice()))["Open invoices"].cell(HEADER, 3)
    assert (heading.value, heading.alignment.horizontal) == ("Date", "right")
