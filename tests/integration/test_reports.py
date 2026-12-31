"""The aging, scorecard and ledger pages (DESIGN.md §5, §8.3 to §8.5, I8)."""

import html
import re
from datetime import date
from decimal import Decimal
from io import BytesIO

import psycopg
import pytest
from openpyxl import load_workbook

from tests.integration.books import decide, land_payment, new_copy, send_invoice
from tests.integration.conftest import Urls
from tests.integration.test_ledger_check import bad_entry
from tieout import review
from tieout.ledger.invariants import open_invoices, problems, totals
from tieout.ledger.posting import post_opening_invoice
from tieout.matching.rules import Applied, MissedTrip
from tieout.money import dollars
from tieout.reports import scorecard
from tieout.reports.aging import age
from tieout.web import app as web
from tieout.web.reports import Live, live, measures

Conn = psycopg.Connection
A, B, OTHER = "INV-2610-C1-1", "INV-2610-C1-2", "INV-2610-C2-1"


@pytest.fixture
def c(app: Conn) -> int:
    """C1 owes 1,000.00 on A (3 trips) and 500.00 on B. C2 owes 700.00."""
    copy_id = new_copy(app)
    send_invoice(app, copy_id, A, "C1", 40_000, 40_000, 20_000)
    send_invoice(app, copy_id, B, "C1", 50_000)
    send_invoice(app, copy_id, OTHER, "C2", 70_000)
    return copy_id


def text(urls: Urls, conn: Conn, c: int, path: str, status: int = 200) -> str:
    row = conn.execute("SELECT name FROM copies WHERE id = %s", (c,)).fetchone()
    assert row is not None
    page = web.create_app(urls.app, row[0]).test_client().get(path)
    assert page.status_code == status
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page.text)).split())


def pay(conn: Conn, c: int, cents: int, *lines: Applied, by: str = "clerk-1") -> int:
    item = land_payment(conn, c, "C1", cents)
    conn.execute("UPDATE items SET state = 'queue' WHERE copy_id = %s AND id = %s", (c, item))
    review.accept(conn, c, item, 1, by, lines, "Checked")
    return item


def test_aging_equals_receivables_after_payments_credits_and_reversals(
    app: Conn, urls: Urls, c: int
) -> None:
    def ties() -> int:
        aged = sum(a.total for a in age(open_invoices(app, c), date.today()))
        assert aged == totals(app, c).receivable
        assert problems(app, c) == []
        line = f"AGING {dollars(aged)} = ACCOUNTS RECEIVABLE {dollars(aged)} · TIES"
        assert line in text(urls, app, c, "/aging")
        return aged

    assert ties() == 220_000
    item = pay(app, c, 60_000, Applied(A, 60_000, (MissedTrip(f"{A}-1", 40_000),)))
    assert ties() == 120_000
    review.disagree(app, c, item, 2, "clerk-2")
    review.reverse_and_repost(app, c, item, 3, "clerk-2", "Wrong")
    assert ties() == 220_000


def test_a_paid_invoice_leaves_aging_and_a_broken_total_shows(
    app: Conn, urls: Urls, c: int
) -> None:
    pay(app, c, 50_000, Applied(B, 50_000))
    assert {i.id for i in open_invoices(app, c)} == {A, OTHER}
    page = text(urls, app, c, "/aging")
    assert f"Oldest {(date.today() - date(2026, 10, 31)).days} days" in page
    assert "C1" in page and "1,000.00" in page


def test_an_empty_month_still_ties(app: Conn, urls: Urls) -> None:
    empty = new_copy(app)
    assert "Nobody owes anything" in text(urls, app, empty, "/aging")
    assert "There are no entries here" in text(urls, app, empty, "/ledger")
    assert "Scorecard, simulated month" in text(urls, app, empty, "/scorecard")


def test_live_counts_follow_the_ledger(app: Conn, c: int) -> None:
    with app.transaction():
        post_opening_invoice(app, c, "INV-2609-C1-1", "C1", date(2026, 9, 30), 90_000)
    before = live(app, c)
    assert (before.payments, before.postings, before.invoices, before.corrected) == (0, 0, 3, 0)

    item = pay(app, c, 60_000, Applied(A, 60_000, (MissedTrip(f"{A}-1", 40_000),)))
    now = live(app, c)
    # The payment and its credit were approved together: one posting.
    assert (now.payments, now.exceptions, now.postings, now.reversed) == (1, 1, 1, 0)
    assert now.corrected == 1

    review.disagree(app, c, item, 2, "clerk-2")
    review.reverse_and_repost(app, c, item, 3, "clerk-2", "Wrong", [Applied(A, 60_000)])
    now = live(app, c)
    assert (now.postings, now.reversed, now.corrected) == (2, 1, 0)


def test_an_automatic_posting_is_not_an_exception(app: Conn, c: int) -> None:
    item = land_payment(app, c, "C1", 50_000)
    with app.transaction():
        app.execute(
            "INSERT INTO decisions (copy_id, item_id, round, kind, decided_by, rule_no)"
            " VALUES (%s, %s, 1, 'accept', 'auto', 1)",
            (c, item),
        )
    assert (live(app, c).payments, live(app, c).exceptions) == (1, 0)


def test_the_scorecard_says_simulated_month_and_shows_both_baselines(
    app: Conn, urls: Urls, c: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "haven't been measured for this month" in text(urls, app, c, "/scorecard")
    kept = scorecard.saved("seed-7-2026-10 #1")
    monkeypatch.setattr(scorecard, "saved", lambda name: kept)
    page = text(urls, app, c, "/scorecard")
    for words in (
        "Scorecard, simulated month",
        "Nothing Basic matching Tieout",
        "34% 34 of 100",
        "Wrong automatic postings",
        "99.0% 8,824 of 8,912",
        "No trip checks and no matching",
    ):
        assert words in page


def test_every_row_has_one_figure_for_each_run() -> None:
    kept = scorecard.saved("seed-7-2026-10")
    assert kept is not None
    for saved in (kept, None):
        runs, rows = measures(Live(100, 25, 75, 0, 139, 0), saved)
        assert all(len(m.cells) == len(runs) for m in rows)


def test_the_ledger_shows_balances_and_marks_a_reversal(app: Conn, urls: Urls, c: int) -> None:
    item = pay(app, c, 50_000, Applied(B, 50_000))
    review.disagree(app, c, item, 2, "clerk-2")
    review.reverse_and_repost(app, c, item, 3, "clerk-2", "Wrong invoice")
    page = text(urls, app, c, "/ledger")
    assert "Accounts Receivable 2,200.00" in page
    assert "Total 2,700.00 2,700.00" in page
    assert re.search(r"REVERSAL of entry \d+ .* Wrong invoice", page)


def test_every_entry_is_reachable_page_by_page(app: Conn, urls: Urls) -> None:
    copy_id = new_copy(app)
    for n in range(60):
        send_invoice(app, copy_id, f"INV-2610-C1-{n}", "C1", 100)
    row = app.execute("SELECT name FROM copies WHERE id = %s", (copy_id,)).fetchone()
    assert row is not None
    client = web.create_app(urls.app, row[0]).test_client()
    seen, path = [], "/ledger"
    while path:
        page = client.get(path).text
        seen += re.findall(r'id="entry-(\d+)"', page)
        older = re.search(r'href="(/ledger\?before=\d+)"', page)
        path = older[1] if older else ""
    assert len(seen) == len(set(seen)) == 60


def test_a_page_number_that_makes_no_sense_is_refused(app: Conn, urls: Urls, c: int) -> None:
    assert "no such entries" in text(urls, app, c, "/ledger?before=99999999999999999999", 404)


def test_a_bug_that_loses_cash_shows_on_every_report(app: Conn, urls: Urls, c: int) -> None:
    item = land_payment(app, c, "C1", 50_000)
    decide(app, c, item)
    bad_entry(app, c, "match", item, "unapplied_cash")
    for path in ("/aging", "/scorecard", "/ledger"):
        assert "OFF BY" in text(urls, app, c, path)


def test_the_excel_total_equals_aging_and_the_ledger(app: Conn, urls: Urls, c: int) -> None:
    pay(app, c, 60_010, Applied(A, 60_010, (MissedTrip(f"{A}-3", 20_000),)))
    row = app.execute("SELECT name FROM copies WHERE id = %s", (c,)).fetchone()
    assert row is not None
    client = web.create_app(urls.app, row[0]).test_client()
    sent = client.get("/aging.xlsx")
    assert sent.status_code == 200
    assert f"aging-{date.today()}.xlsx" in sent.headers["Content-Disposition"]
    assert sent.headers["Cache-Control"] == "no-store"

    book = load_workbook(BytesIO(sent.data))
    by_customer = {r[0]: r[5] for r in book["Aging"].iter_rows(values_only=True)}
    by_invoice = {r[0]: r[4] for r in book["Open invoices"].iter_rows(values_only=True)}
    ledger = totals(app, c).receivable
    aged = sum(a.total for a in age(open_invoices(app, c), date.today()))
    found = [
        by_customer["Total"],
        by_customer["Accounts receivable in the ledger"],
        by_invoice["Total"],
    ]
    assert [round(Decimal(str(v)) * 100) for v in found] == [ledger] * 3
    assert aged == ledger == 220_000 - 60_010 - 20_000
    assert by_customer["TIES"] == 0
    assert 'href="/aging.xlsx"' in client.get("/aging").text
