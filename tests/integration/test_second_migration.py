"""Links, first opens and the cash entry rule (DESIGN.md §6, §9.2, §9.4, §9.6), on real Postgres."""

import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_urlsafe

import psycopg
import pytest
from psycopg import errors

from tests.integration.books import create_copy, land_payment, new_copy
from tests.integration.conftest import Copy, Urls
from tests.integration.test_schema import post_cash as raw_cash
from tieout.db.migrate import MIGRATIONS
from tieout.ledger.invariants import problems, totals
from tieout.ledger.posting import post_cash, reverse

Conn = psycopg.Connection
HAND_OUT = "UPDATE copies SET handed_out_at = now() WHERE id = %s"


def test_section_6_shows_exactly_the_migrations() -> None:
    design = (Path(__file__).parents[2] / "DESIGN.md").read_text()
    section = design.split("\n## §6 ")[1].split("\n## §7 ")[0]
    shown = re.findall(r"```sql\n(.*?)```", section, re.DOTALL)
    files = sorted(MIGRATIONS.glob("*.sql"))
    assert [x.strip() for x in shown] == [f.read_text().strip() for f in files]


def visitor_copy(owner: Conn, app: Conn, purpose: str = "visitor") -> int:
    copy_id = create_copy(app)
    owner.execute(
        "UPDATE copies SET purpose = %s, link_code = %s WHERE id = %s",
        (purpose, token_urlsafe(32), copy_id),
    )
    return copy_id


def test_the_app_can_hand_out_a_copy_once(owner: Conn, app: Conn) -> None:
    c = visitor_copy(owner, app)
    app.execute(HAND_OUT, (c,))
    for conn in (app, owner):
        for again in ("now() + interval '1 hour'", "NULL"):
            with pytest.raises(errors.RaiseException, match="already handed out"):
                conn.execute(f"UPDATE copies SET handed_out_at = {again} WHERE id = {c}")  # noqa: S608


@pytest.mark.parametrize(
    "change",
    [
        "INSERT INTO copies (name) VALUES ('mine')",
        "UPDATE copies SET name = 'mine'",
        "UPDATE copies SET purpose = 'tester'",
        "UPDATE copies SET link_code = NULL",
        "UPDATE copies SET created_at = now()",
        "DELETE FROM copies",
        "UPDATE item_opens SET first_opened_at = now()",
        "DELETE FROM item_opens",
        "INSERT INTO item_opens VALUES (1, 1, '2026-01-01')",
    ],
)
def test_the_app_cannot_change_anything_else(app: Conn, change: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute(change)


@pytest.mark.parametrize(
    ("purpose", "code", "handed_out"),
    [
        (None, token_urlsafe(32), False),
        ("read_only", token_urlsafe(32), False),
        (None, None, True),
        ("read_only", None, True),
        ("visitor", "short", False),
        ("visitor", "", False),
        ("visitor", "/" * 43, False),
        ("someone", None, False),
    ],
)
def test_links_the_database_refuses(
    owner: Conn, app: Conn, purpose: str | None, code: str | None, handed_out: bool
) -> None:
    c = create_copy(app)
    with pytest.raises(errors.CheckViolation):
        owner.execute(
            "UPDATE copies SET purpose = %s, link_code = %s,"
            " handed_out_at = CASE WHEN %s THEN now() END WHERE id = %s",
            (purpose, code, handed_out, c),
        )


def test_no_two_copies_share_a_link_and_a_used_link_can_be_switched_off(
    owner: Conn, app: Conn
) -> None:
    first, second = visitor_copy(owner, app, "tester"), visitor_copy(owner, app, "tester")
    with pytest.raises(errors.UniqueViolation):
        owner.execute(
            "UPDATE copies SET link_code = (SELECT link_code FROM copies WHERE id = %s)"
            " WHERE id = %s",
            (first, second),
        )
    app.execute(HAND_OUT, (first,))
    owner.execute("UPDATE copies SET link_code = NULL WHERE id = %s", (first,))


def test_only_the_first_open_counts(app: Conn, copy: Copy) -> None:
    opened = "INSERT INTO item_opens (copy_id, item_id) VALUES (%s, %s) ON CONFLICT DO NOTHING"
    look = "SELECT first_opened_at FROM item_opens WHERE copy_id = %s"
    app.execute(opened, (copy.id, copy.item))
    before = app.execute(look, (copy.id,)).fetchall()
    app.execute(opened, (copy.id, copy.item))
    assert len(before) == 1
    assert app.execute(look, (copy.id,)).fetchall() == before


def test_a_new_cash_entry_needs_the_old_one_reversed(app: Conn) -> None:
    c = new_copy(app)
    item = land_payment(app, c, "C1", 47_520)
    for _ in range(2):
        with pytest.raises(errors.UniqueViolation, match="already has a cash entry"):
            with app.transaction():
                post_cash(app, c, item)
        row = app.execute(
            "SELECT max(id) FROM ledger_entries WHERE copy_id = %s AND kind = 'cash'", (c,)
        ).fetchone()
        assert row is not None
        with app.transaction():
            reverse(app, c, row[0], "wrong amount")
        assert totals(app, c).received == 0
        with app.transaction():
            post_cash(app, c, item)
        assert totals(app, c).received == 47_520
    assert problems(app, c) == []


def second_waits_then_fails(
    urls: Urls, watcher: Conn, act: Callable[[Conn], object], error: type[Exception]
) -> None:
    """Both act at the same moment, on two real connections. The first one commits."""
    slow = "-c statement_timeout=10s"
    with (
        psycopg.connect(urls.app, autocommit=True, options=slow) as ana,
        psycopg.connect(urls.app, autocommit=True, options=slow) as ben,
        ThreadPoolExecutor(1) as pool,
    ):
        with ana.transaction():
            act(ana)
            waiting = pool.submit(act, ben)
            pids = (ana.info.backend_pid, ben.info.backend_pid)
            deadline = time.monotonic() + 5
            while watcher.execute("SELECT %s = ANY(pg_blocking_pids(%s))", pids).fetchone() != (
                True,
            ):
                assert time.monotonic() < deadline, "the second one never had to wait"
                time.sleep(0.01)
        with pytest.raises(error):
            waiting.result()


def test_two_visitors_cannot_take_the_same_copy(urls: Urls, owner: Conn, app: Conn) -> None:
    c = visitor_copy(owner, app)
    second_waits_then_fails(
        urls, owner, lambda conn: conn.execute(HAND_OUT, (c,)), errors.RaiseException
    )


def test_two_cash_entries_at_once_post_one(urls: Urls, owner: Conn, app: Conn, copy: Copy) -> None:
    second_waits_then_fails(
        urls, owner, lambda conn: raw_cash(conn, copy, 47_520, 47_520), errors.UniqueViolation
    )
    assert totals(app, copy.id).received == 47_520
