"""ledger check, the fix command, and eval's database side (DESIGN.md §1.4, §10)."""

import psycopg
import pytest

from tests.integration.books import land_payment, new_copy, new_item, send_invoice
from tieout import review
from tieout.eval import score_copy
from tieout.ledger.__main__ import check, fix
from tieout.ledger.invariants import problems, totals
from tieout.ledger.posting import LedgerOff, PostingRefused
from tieout.matching.rules import Applied

Conn = psycopg.Connection


@pytest.fixture
def c(app: Conn) -> int:
    copy_id = new_copy(app)
    send_invoice(app, copy_id, "INV", "C1", 50_000)
    return copy_id


def name(conn: Conn, c: int) -> str:
    row = conn.execute("SELECT name FROM copies WHERE id = %s", (c,)).fetchone()
    assert row is not None
    return row[0]


def queued(conn: Conn, c: int, cents: int) -> int:
    item = land_payment(conn, c, "C1", cents)
    conn.execute("UPDATE items SET state = 'queue' WHERE copy_id = %s AND id = %s", (c, item))
    return item


def broken_match(conn: Conn, c: int, item: int) -> int:
    """A bug: 250.00 leaves unapplied cash but lands in revenue, not on the invoice."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO decisions (copy_id, item_id, round, kind, decided_by)"
            " VALUES (%s, %s, 1, 'accept', 'clerk')",
            (c, item),
        )
        entry = bad_entry(conn, c, "match", item, "unapplied_cash")
        conn.execute(
            "UPDATE items SET state = 'posted', round = 2 WHERE copy_id = %s AND id = %s", (c, item)
        )
    return entry


def bad_entry(conn: Conn, c: int, kind: str, item: int, debit: str) -> int:
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO ledger_entries (copy_id, kind, item_id, round, reason)"
            " VALUES (%s, %s, %s, %s, 'bug') RETURNING id",
            (c, kind, item, 1 if kind == "match" else None),
        ).fetchone()
        assert row is not None
        conn.execute(
            "INSERT INTO ledger_lines"
            " (copy_id, entry_id, line_no, account, debit_cents, credit_cents)"
            " VALUES (%(c)s, %(e)s, 1, %(a)s, 25000, 0),"
            " (%(c)s, %(e)s, 2, 'route_revenue', 0, 25000)",
            {"c": c, "e": row[0], "a": debit},
        )
    return row[0]


def test_check_passes_when_everything_ties(
    app: Conn, c: int, capsys: pytest.CaptureFixture[str]
) -> None:
    item = queued(app, c, 60_000)
    review.accept(app, c, item, 1, "clerk", [Applied("INV", 20_000)], "part")
    assert check(app, name(app, c)) == 0
    assert "TIES · accounts receivable 300.00" in capsys.readouterr().out


def test_check_with_nothing_to_check_fails(app: Conn) -> None:
    assert check(app, "no such copy") == 1


def test_check_names_the_broken_entry(
    app: Conn, c: int, capsys: pytest.CaptureFixture[str]
) -> None:
    good = queued(app, c, 10_000)
    review.accept(app, c, good, 1, "clerk", [Applied("INV", 10_000)], "part")
    entry = broken_match(app, c, queued(app, c, 25_000))
    assert [(p.rule, p.entry_id) for p in problems(app, c)] == [("I2", None), ("I2", entry)]
    assert check(app, name(app, c)) == 1
    out = capsys.readouterr().out
    assert "OFF BY 250.00" in out
    assert "0 of 1 copies tie." in out


def test_fix_reverses_the_posting_and_a_person_can_post_it_again(
    app: Conn, owner: Conn, c: int
) -> None:
    item = queued(app, c, 25_000)
    entry = broken_match(app, c, item)
    review.disagree(app, c, item, 2, "ben")
    with pytest.raises(LedgerOff):  # the site can't fix it
        review.reverse_and_repost(app, c, item, 3, "ben", "wrong")

    assert fix(owner, name(app, c), entry, "adam", "The match credited revenue") == 0
    assert problems(app, c) == []
    row = app.execute(
        "SELECT state, round FROM items WHERE copy_id = %s AND id = %s", (c, item)
    ).fetchone()
    assert row is not None
    assert row[0] == "reopened"
    review.accept(app, c, item, row[1], "clerk", [Applied("INV", 25_000)], "right this time")
    assert (totals(app, c).applied, totals(app, c).unapplied) == (25_000, 0)

    assert fix(owner, name(app, c), entry, "adam", "again") == 1  # the totals tie now


def test_fix_needs_the_owner_login(app: Conn, c: int) -> None:
    entry = broken_match(app, c, queued(app, c, 25_000))
    with pytest.raises(LedgerOff, match="owner"):
        review.fix_posting(app, c, entry, "adam", "why")
    assert totals(app, c).off_by != 0


def test_fix_refuses_when_nothing_is_broken(app: Conn, owner: Conn, c: int) -> None:
    item = queued(app, c, 10_000)
    review.accept(app, c, item, 1, "clerk", [Applied("INV", 10_000)], "part")
    row = app.execute(
        "SELECT id FROM ledger_entries WHERE copy_id = %s AND kind = 'match'", (c,)
    ).fetchone()
    assert row is not None
    with pytest.raises(PostingRefused, match="Use Disagree"):
        review.fix_posting(owner, c, row[0], "adam", "why")


def test_fix_refuses_a_cash_entry(app: Conn, owner: Conn, c: int) -> None:
    """Reversing it would tie the totals but leave real money out of the books."""
    entry = bad_entry(app, c, "cash", new_item(app, c, "payment"), "cash")
    assert totals(app, c).off_by == 25_000
    assert fix(owner, name(app, c), entry, "adam", "why") == 1
    assert totals(app, c).off_by == 25_000


def test_eval_catches_a_wrong_automatic_posting(
    app: Conn, owner: Conn, evaluator: Conn, c: int
) -> None:
    """The answer says INV2. The run posted INV."""
    send_invoice(app, c, "INV2", "C1", 50_000)
    item = land_payment(app, c, "C1", 50_000)
    row = app.execute(
        "SELECT bank_ref FROM payments WHERE copy_id = %s AND item_id = %s", (c, item)
    ).fetchone()
    assert row is not None
    owner.execute("INSERT INTO answer_key.matches VALUES (%s, %s, 'INV2', 50000)", (c, row[0]))
    review.accept(app, c, item, 1, review.AUTO, [Applied("INV", 50_000)], "exact", 1)
    assert score_copy(evaluator, c).wrong == (row[0],)
    # A person fixing it later doesn't hide it.
    review.disagree(app, c, item, 2, "ben")
    review.reverse_and_repost(app, c, item, 3, "ben", "wrong", [Applied("INV2", 50_000)])
    assert score_copy(evaluator, c).wrong == (row[0],)
