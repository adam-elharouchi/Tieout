"""The posting flow (DESIGN.md §7, §6.3, §10) against real Postgres."""

from collections import defaultdict
from datetime import date
from pathlib import Path

import psycopg
import pytest

from tests.integration.books import land_payment, new_copy, new_item, send_invoice
from tests.integration.conftest import Urls
from tieout import review
from tieout.bank import COLUMNS, load_bank_file
from tieout.corrections import queue_corrections
from tieout.files import read_corrections, read_routes, read_trips
from tieout.generator.files import month_files
from tieout.generator.load import load
from tieout.generator.month import generate
from tieout.ledger.invariants import Totals, totals
from tieout.ledger.posting import LedgerOff, PostingRefused, open_balance
from tieout.matching.evidence import invoice_states, saved_suggestions
from tieout.matching.rules import Applied, MissedTrip
from tieout.run import book, check_and_bill

Conn = psycopg.Connection
FULL = [Applied("INV", 50_000)]


@pytest.fixture
def c(app: Conn) -> int:
    copy_id = new_copy(app)
    send_invoice(app, copy_id, "INV", "C1", 20_000, 20_000, 10_000)
    send_invoice(app, copy_id, "INV2", "C2", 50_000)
    return copy_id


@pytest.fixture
def item(app: Conn, c: int) -> int:
    """A $500 payment that needs a person."""
    found = land_payment(app, c, "C1", 50_000)
    app.execute("UPDATE items SET state = 'queue' WHERE copy_id = %s AND id = %s", (c, found))
    return found


def state(conn: Conn, c: int, item: int) -> tuple[str, int]:
    row = conn.execute(
        "SELECT state, round FROM items WHERE copy_id = %s AND id = %s", (c, item)
    ).fetchone()
    assert row is not None
    return row[0], row[1]


def kinds(conn: Conn, c: int, item: int) -> list[str]:
    rows = conn.execute(
        "SELECT kind FROM ledger_entries WHERE copy_id = %s AND item_id = %s ORDER BY id", (c, item)
    ).fetchall()
    return [row[0] for row in rows]


def test_accept_saves_the_decision_the_match_and_the_credit(app: Conn, c: int, item: int) -> None:
    lines = [Applied("INV", 30_000, (MissedTrip("INV-1", 20_000),))]
    done = review.accept(app, c, item, 1, "clerk", lines, "short", rule=2)
    assert (done.saved, done.decision.kind, done.decision.by) == (True, "accept", "clerk")
    assert done.decision.rule == 2
    assert state(app, c, item) == ("posted", 2)
    assert kinds(app, c, item) == ["cash", "match", "credit"]
    assert open_balance(app, c, "INV") == 0
    assert totals(app, c) == Totals(50_000, 30_000, 20_000, 50_000)


def test_accept_again_shows_the_first_result_and_posts_nothing(
    app: Conn, c: int, item: int
) -> None:
    first = review.accept(app, c, item, 1, "ana", FULL, "exact")
    again = review.accept(app, c, item, 1, "ben", [Applied("INV2", 50_000)], "other")
    assert (again.saved, again.decision) == (False, first.decision)
    assert again.decision.by == "ana"
    assert kinds(app, c, item) == ["cash", "match"]
    assert review.decision(app, c, item, 1) == first.decision  # what the page asks
    assert review.decision(app, c, item, 2) is None


@pytest.mark.parametrize(
    ("lines", "why"),
    [
        ([], "at least one invoice"),
        ([Applied("INV", 50_001)], "more than it owes"),
        ([Applied("INV", 30_000), Applied("INV2", 30_000)], "more than the payment has left"),
        ([Applied("INV", 100), Applied("INV", 100)], "only once"),
        ([Applied("INV", 0)], "more than zero"),
        ([Applied("INV", -5), Applied("INV2", 10)], "more than zero"),
        ([Applied("INV", 40_000, (MissedTrip("INV-1", 1),))], "more than it owes"),
        ([Applied("INV", 100, (MissedTrip("INV2-1", 1),))], "billed on INV"),
    ],
)
def test_refused_accept_leaves_nothing_behind(
    app: Conn, c: int, item: int, lines: list[Applied], why: str
) -> None:
    before = totals(app, c)
    with pytest.raises(PostingRefused, match=why):
        review.accept(app, c, item, 1, "clerk", lines, "why")
    assert totals(app, c) == before
    assert state(app, c, item) == ("queue", 1)
    assert review.decision(app, c, item, 1) is None


def test_reject_keeps_it_in_the_queue_for_a_manual_match(app: Conn, c: int, item: int) -> None:
    review.reject(app, c, item, 1, "clerk")
    assert state(app, c, item) == ("queue", 2)
    assert kinds(app, c, item) == ["cash"]
    assert review.accept(app, c, item, 2, "clerk", FULL, "by hand").saved
    assert state(app, c, item) == ("posted", 3)


def test_old_page_after_a_reject_sees_the_reject(app: Conn, c: int, item: int) -> None:
    review.reject(app, c, item, 1, "ana")
    late = review.accept(app, c, item, 1, "ben", FULL, "exact")
    assert (late.saved, late.decision.kind, late.decision.by) == (False, "reject", "ana")
    with pytest.raises(PostingRefused, match="Open it again"):
        review.accept(app, c, item, 9, "ben", FULL, "exact")


def test_disagree_then_keep(app: Conn, c: int, item: int) -> None:
    review.accept(app, c, item, 1, "ana", FULL, "exact")
    before = totals(app, c)
    review.disagree(app, c, item, 2, "ben")
    assert state(app, c, item) == ("reopened", 3)
    with pytest.raises(PostingRefused, match="already posted"):
        review.accept(app, c, item, 3, "ben", FULL, "again")
    review.keep(app, c, item, 3, "manager")
    assert (state(app, c, item), totals(app, c)) == (("posted", 4), before)


def test_disagree_then_reverse_and_repost(app: Conn, c: int, item: int) -> None:
    lines = [Applied("INV", 30_000, (MissedTrip("INV-1", 20_000),))]
    review.accept(app, c, item, 1, "ana", lines, "short")
    review.disagree(app, c, item, 2, "ben")
    right = [Applied("INV2", 50_000)]
    review.reverse_and_repost(app, c, item, 3, "ben", "C2 paid through C1", right)
    assert state(app, c, item) == ("posted", 4)
    assert kinds(app, c, item) == ["cash", "match", "credit", "reversal", "reversal", "match"]
    assert (open_balance(app, c, "INV"), open_balance(app, c, "INV2")) == (50_000, 0)


def test_reverse_without_the_right_invoice_stays_reopened(app: Conn, c: int, item: int) -> None:
    review.accept(app, c, item, 1, "ana", FULL, "exact")
    review.disagree(app, c, item, 2, "ben")
    review.reverse_and_repost(app, c, item, 3, "ben", "wrong")
    assert state(app, c, item) == ("reopened", 4)
    assert totals(app, c) == Totals(50_000, 0, 50_000, 100_000)
    for action in (review.keep, review.disagree):
        with pytest.raises(PostingRefused):
            action(app, c, item, 4, "ben")
    review.accept(app, c, item, 4, "ben", FULL, "found it")
    assert state(app, c, item) == ("posted", 5)


def test_moves_that_make_no_sense_are_refused(app: Conn, c: int, item: int) -> None:
    for action in (review.keep, review.disagree):
        with pytest.raises(PostingRefused):
            action(app, c, item, 1, "x")
    with pytest.raises(PostingRefused):
        review.reverse_and_repost(app, c, item, 1, "x", "why")
    review.accept(app, c, item, 1, "x", FULL, "exact")
    with pytest.raises(PostingRefused):
        review.reject(app, c, item, 2, "x")
    assert state(app, c, item) == ("posted", 2)


def test_totals_that_do_not_tie_stop_all_posting(app: Conn, c: int, item: int) -> None:
    """Broken on purpose: a balanced entry that books cash as revenue."""
    with app.transaction():
        spare = new_item(app, c, "payment")
        row = app.execute(
            "INSERT INTO ledger_entries (copy_id, kind, item_id, reason)"
            " VALUES (%s, 'cash', %s, 'bug') RETURNING id",
            (c, spare),
        ).fetchone()
        assert row is not None
        app.execute(
            "INSERT INTO ledger_lines"
            " (copy_id, entry_id, line_no, account, debit_cents, credit_cents)"
            " VALUES (%(c)s, %(e)s, 1, 'cash', 25000, 0),"
            " (%(c)s, %(e)s, 2, 'route_revenue', 0, 25000)",
            {"c": c, "e": row[0]},
        )
    with pytest.raises(LedgerOff, match="off by 250.00"):
        review.accept(app, c, item, 1, "clerk", FULL, "exact")
    assert state(app, c, item) == ("queue", 1)
    with pytest.raises(LedgerOff):
        land_payment(app, c, "C1", 100)
    land_payment(app, new_copy(app), "C1", 100)  # another copy isn't affected


def test_nothing_posts_from_a_partly_loaded_file(app: Conn, owner: Conn, c: int) -> None:
    number = "INV-2610-C1-1"
    send_invoice(app, c, number, "C1", 700)
    app.execute("INSERT INTO customer_names VALUES (%s, 'Mill', 'C1')", (c,))
    row = f"BK1,Mill,2026-11-02,700,{number}"
    load_bank_file(app, c, "\n".join([",".join(COLUMNS), row, ""]).encode())
    expect = "UPDATE bank_files SET expected_lines = %s WHERE copy_id = %s"

    owner.execute(expect, (51, c))  # as if the load had stopped at line 1 of 51
    assert review.match_new_payments(app, c).total() == 0
    [item] = [r[0] for r in app.execute("SELECT id FROM items WHERE copy_id = %s", (c,))]
    with pytest.raises(PostingRefused, match="1 of 51 loaded"):
        review.accept(app, c, item, 1, "clerk", [Applied(number, 700)], "exact")

    owner.execute(expect, (1, c))
    assert review.match_new_payments(app, c) == {1: 1}
    assert state(app, c, item) == ("posted", 2)


def test_whole_month_matches_the_answer_key(
    urls: Urls, app: Conn, evaluator: Conn, tmp_path: Path
) -> None:
    october = date(2026, 10, 1)
    month = generate(7, october)
    for name, content in month_files(month).items():
        (tmp_path / name).write_bytes(content)
    copy_name = load(urls.owner, month, "review")
    row = app.execute("SELECT id FROM copies WHERE name = %s", (copy_name,)).fetchone()
    assert row is not None
    c = row[0]
    billed = check_and_bill(
        read_trips(tmp_path), read_routes(tmp_path), read_corrections(tmp_path), october
    )
    printed = book(app, c, tmp_path, billed)
    assert "MATCH    75 posted by rule 1, 25 in the queue" in printed
    assert "AI       2 suggested from saved answers, 0 failed the checks, 0 with" in printed
    assert printed.endswith("TIES")

    right: dict[str, dict[str, int]] = defaultdict(dict)
    for ref, invoice, cents in evaluator.execute(
        "SELECT bank_ref, invoice_id, amount_cents FROM answer_key.matches WHERE copy_id = %s", (c,)
    ):
        right[ref][invoice] = cents
    posted: dict[str, dict[str, int]] = defaultdict(dict)
    for ref, invoice, cents in app.execute(
        "SELECT p.bank_ref, l.invoice_id, l.credit_cents FROM ledger_entries e"
        " JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        " JOIN payments p ON p.copy_id = e.copy_id AND p.item_id = e.item_id"
        " WHERE e.copy_id = %s AND e.kind = 'match' AND l.invoice_id IS NOT NULL",
        (c,),
    ):
        posted[ref][invoice] = cents
    assert len(posted) == 75
    assert all(right[ref] == found for ref, found in posted.items())

    # Running it again changes nothing.
    before = totals(app, c)
    assert review.match_new_payments(app, c).total() == 0
    assert totals(app, c) == before

    # Three unpaid invoices get their own item. The other three credits sit with a payment.
    fixes = app.execute(
        "SELECT c.item_id, c.invoice_id, c.action FROM invoice_corrections c WHERE copy_id = %s",
        (c,),
    ).fetchall()
    late = {
        r[0]
        for r in evaluator.execute(
            "SELECT subject_id FROM answer_key.planted_errors"
            " WHERE copy_id = %s AND error_kind = 'late_correction'",
            (c,),
        )
    }
    assert [action for *_, action in fixes] == ["reissue"] * 3
    assert {number for _, number, _ in fixes} < late

    # Accept every single suggestion. Each one fits, and the books still tie.
    queue = app.execute(
        "SELECT p.item_id, p.bank_ref FROM payments p JOIN items i"
        " ON i.copy_id = p.copy_id AND i.id = p.item_id"
        " WHERE i.copy_id = %s AND i.state = 'queue' ORDER BY 1",
        (c,),
    ).fetchall()
    assert len(queue) == 25
    accepted = 0
    for item_id, ref in queue:
        found = saved_suggestions(app, c, item_id)
        if len(found) != 1:
            continue
        [(rule, s)] = found
        review.accept(app, c, item_id, 1, "clerk", s.lines, s.reason, rule)
        assert {x.invoice_id: x.cents for x in s.lines} == right[ref]
        accepted += 1
    assert accepted == 19  # 25, less 4 with no suggestion and 2 that show both invoices
    assert totals(app, c).off_by == 0
    assert open_balance(app, c, "INV-2610-C01-1") == 160_000  # the golden case
    assert invoice_states(app, c)["INV-2610-C01-1"].missed == ()

    for fix, number, action in fixes:
        review.accept_correction(app, c, fix, 1, "clerk", action, date(2026, 11, 20))
        books = invoice_states(app, c)
        assert (books[number].open_cents, books[number].replaced_by) == (0, f"{number}R")
    # All six are settled, and no trip that didn't run is still being charged for.
    live = app.execute(
        "SELECT count(*) FROM invoice_lines l JOIN trip_corrections t USING (copy_id, trip_id)"
        " WHERE l.copy_id = %s AND t.status = 'missed' AND l.invoice_id <> ALL(%s)"
        " AND NOT EXISTS (SELECT 1 FROM credited_trips x WHERE x.copy_id = l.copy_id"
        "   AND x.trip_id = l.trip_id AND x.released_by_entry_id IS NULL)",
        (c, [number for _, number, _ in fixes]),
    ).fetchone()
    assert live == (0,)
    assert queue_corrections(app, c) == 0
    count = "SELECT count(*) FROM items WHERE copy_id = %s AND kind = 'correction'"
    assert app.execute(count, (c,)).fetchone() == (3,)
    assert totals(app, c).off_by == 0
