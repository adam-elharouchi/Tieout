"""I5: two people act at the same moment, on two real connections (DESIGN.md §7.4).

Most tests hold the first person's decision just before its commit, wait until Postgres says the
second person is blocked by it, and only then let go. So the overlap is certain, not lucky.
"""

import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date
from threading import Barrier

import psycopg
import pytest

from tests.integration.books import land_payment, new_copy, send_invoice
from tests.integration.conftest import Urls
from tieout import review
from tieout.bank import COLUMNS, load_bank_file
from tieout.corrections import queue_corrections, save_corrections
from tieout.ledger.invariants import Totals, totals
from tieout.ledger.posting import PostingRefused, open_balance
from tieout.matching.rules import Applied, MissedTrip
from tieout.records import Correction

Conn = psycopg.Connection
INV, OTHER = "INV-2610-C1-1", "INV-2610-C2-1"
FULL = [Applied(INV, 50_000)]
NOV_20 = date(2026, 11, 20)


@pytest.fixture
def ben(urls: Urls) -> Iterator[Conn]:
    """The second person's connection. The first person, Ana, uses app."""
    with psycopg.connect(urls.app, autocommit=True, options="-c statement_timeout=10s") as conn:
        yield conn


@pytest.fixture
def c(app: Conn) -> int:
    copy_id = new_copy(app)
    send_invoice(app, copy_id, INV, "C1", 20_000, 20_000, 10_000)
    send_invoice(app, copy_id, OTHER, "C2", 50_000)
    app.execute("INSERT INTO customer_names VALUES (%s, 'Alder', 'C1')", (copy_id,))
    return copy_id


def queued(conn: Conn, c: int, cents: int = 50_000) -> int:
    item = land_payment(conn, c, "C1", cents)
    conn.execute("UPDATE items SET state = 'queue' WHERE copy_id = %s AND id = %s", (c, item))
    return item


def overlap[T](
    ana: Conn, ben: Conn, watcher: Conn, first: Callable[[], object], second: Callable[[], T]
) -> Future[T]:
    """Ana acts but hasn't committed. Ben acts and has to wait. Then Ana commits."""
    with ThreadPoolExecutor(1) as pool:
        with ana.transaction():
            first()
            waiting = pool.submit(second)
            wait_until_blocked(watcher, ben, ana)
            assert not waiting.done()
    return waiting


def wait_until_blocked(watcher: Conn, blocked: Conn, by: Conn) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        row = watcher.execute(
            "SELECT %s = ANY(pg_blocking_pids(%s))",
            (by.info.backend_pid, blocked.info.backend_pid),
        ).fetchone()
        if row == (True,):
            return
        time.sleep(0.01)
    raise AssertionError("The second person never had to wait, so nothing overlapped.")


def count(conn: Conn, c: int, kind: str) -> int:
    row = conn.execute(
        "SELECT count(*) FROM ledger_entries WHERE copy_id = %s AND kind = %s", (c, kind)
    ).fetchone()
    assert row is not None
    return row[0]


def state(conn: Conn, c: int, item: int) -> tuple[str, int]:
    row = conn.execute(
        "SELECT state, round FROM items WHERE copy_id = %s AND id = %s", (c, item)
    ).fetchone()
    assert row is not None
    return row[0], row[1]


def miss_a_trip(conn: Conn, c: int) -> None:
    fix = Correction(f"{INV}-1", None, None, None, "missed", "Bus broke down", "ops-1", NOV_20)
    save_corrections(conn, c, [fix])


def bank_file(*rows: str) -> bytes:
    return "\n".join([",".join(COLUMNS), *rows, ""]).encode()


def test_i5_second_accept_sees_the_first_decision(
    app: Conn, ben: Conn, owner: Conn, c: int
) -> None:
    item = queued(app, c)
    late = overlap(
        app,
        ben,
        owner,
        lambda: review.accept(app, c, item, 1, "ana", FULL, "exact"),
        lambda: review.accept(ben, c, item, 1, "ben", [Applied(OTHER, 50_000)], "other"),
    ).result()
    assert (late.saved, late.decision.by, late.decision.kind) == (False, "ana", "accept")
    assert late.decision.at == review.decision(app, c, item, 1).at  # type: ignore[union-attr]
    assert count(app, c, "match") == 1
    assert (open_balance(app, c, INV), open_balance(app, c, OTHER)) == (0, 50_000)

    # Ben disagrees, which sends it back for another look.
    review.disagree(ben, c, item, 2, "ben")
    assert state(app, c, item) == ("reopened", 3)


def test_second_accept_goes_through_if_the_first_one_fails(
    app: Conn, ben: Conn, owner: Conn, c: int
) -> None:
    item = queued(app, c)
    with ThreadPoolExecutor(1) as pool:
        with app.transaction() as ana:
            review.accept(app, c, item, 1, "ana", FULL, "exact")
            waiting = pool.submit(review.accept, ben, c, item, 1, "ben", FULL, "exact")
            wait_until_blocked(owner, ben, app)
            raise psycopg.Rollback(ana)
    done = waiting.result()
    assert (done.saved, done.decision.by) == (True, "ben")
    assert count(app, c, "match") == 1


def test_accept_and_reject_at_once(app: Conn, ben: Conn, owner: Conn, c: int) -> None:
    item = queued(app, c)
    late = overlap(
        app,
        ben,
        owner,
        lambda: review.reject(app, c, item, 1, "ana"),
        lambda: review.accept(ben, c, item, 1, "ben", FULL, "exact"),
    ).result()
    assert (late.saved, late.decision.kind) == (False, "reject")
    assert (state(app, c, item), count(app, c, "match")) == (("queue", 2), 0)


def test_two_payments_for_one_invoice(app: Conn, ben: Conn, owner: Conn, c: int) -> None:
    one, two = queued(app, c), queued(app, c)
    late = overlap(
        app,
        ben,
        owner,
        lambda: review.accept(app, c, one, 1, "ana", FULL, "exact"),
        lambda: review.accept(ben, c, two, 1, "ben", FULL, "exact"),
    )
    with pytest.raises(PostingRefused, match="more than it owes"):
        late.result()
    assert (state(app, c, two), open_balance(app, c, INV)) == (("queue", 1), 0)
    assert totals(app, c) == Totals(100_000, 50_000, 50_000, 50_000)


def test_one_missed_trip_is_credited_once(app: Conn, ben: Conn, owner: Conn, c: int) -> None:
    """Ana credits it with the payment while Ben accepts the correction."""
    miss_a_trip(app, c)
    queue_corrections(app, c)
    row = app.execute(
        "SELECT id FROM items WHERE copy_id = %s AND kind = 'correction'", (c,)
    ).fetchone()
    assert row is not None
    item = queued(app, c, 30_000)
    lines = [Applied(INV, 30_000, (MissedTrip(f"{INV}-1", 20_000),))]
    late = overlap(
        app,
        ben,
        owner,
        lambda: review.accept(app, c, item, 1, "ana", lines, "short"),
        lambda: review.accept_correction(ben, c, row[0], 1, "ben", "credit", NOV_20),
    ).result()
    assert (late.saved, late.decision.by) == (False, "auto")  # it closed by itself
    assert (count(app, c, "credit"), open_balance(app, c, INV)) == (1, 0)


def test_automatic_run_survives_a_person_paying_the_invoice_first(
    app: Conn, ben: Conn, owner: Conn, c: int
) -> None:
    by_hand = queued(app, c)
    load_bank_file(
        app,
        c,
        bank_file(f"BK1,Alder,2026-11-12,50000,{INV}", f"BK2,Alder,2026-11-11,1,{INV}"),
    )
    rules = overlap(
        app,
        ben,
        owner,
        lambda: review.accept(app, c, by_hand, 1, "ana", FULL, "by hand"),
        lambda: review.match_new_payments(ben, c),
    ).result()
    assert (rules[1], rules.total()) == (0, 2)  # both are in the queue, and the run finished
    assert count(app, c, "match") == 1
    assert totals(app, c).off_by == 0


def test_queueing_a_payment_does_not_wait_for_a_person(app: Conn, ben: Conn, c: int) -> None:
    """If it waited, an automatic run and a person could each wait for the other's invoice."""
    by_hand = queued(app, c, 10_000)
    load_bank_file(app, c, bank_file(f"BK1,Alder,2026-11-10,30000,{INV}"))
    ben.execute("SET statement_timeout = '2s'")
    with app.transaction():
        review.accept(app, c, by_hand, 1, "ana", [Applied(INV, 10_000)], "part")
        assert review.match_new_payments(ben, c) == {2: 1}


def test_many_races_with_nobody_held_back(app: Conn, ben: Conn, c: int) -> None:
    """Both press at once, 40 times, on whatever timing they get. Even rounds share a payment."""
    ready = Barrier(2)
    send_invoice(app, c, "INV-2610-C1-2", "C1", 4_000)
    items = [(queued(app, c, 100), queued(app, c, 100)) for _ in range(40)]

    def press(conn: Conn, by: str, side: int) -> list[bool]:
        saved = []
        for n, pair in enumerate(items):
            # The two invoices are listed in opposite orders, the usual way to get stuck.
            lines = [Applied(INV, 50), Applied("INV-2610-C1-2", 50)][:: 1 if side else -1]
            ready.wait(timeout=10)
            item = pair[side if n % 2 else 0]
            saved.append(review.accept(conn, c, item, 1, by, lines, "race").saved)
        return saved

    with ThreadPoolExecutor(2) as pool:
        ana = pool.submit(press, app, "ana", 0)
        bens = pool.submit(press, ben, "ben", 1)
        both = list(zip(ana.result(), bens.result(), strict=True))
    assert all(sum(pair) == (2 if n % 2 else 1) for n, pair in enumerate(both))
    assert count(app, c, "match") == 60
    assert totals(app, c).applied == 6_000


def test_two_people_load_and_match_the_same_file(app: Conn, ben: Conn, c: int) -> None:
    content = bank_file(
        f"BK1,Alder,2026-11-10,50000,{INV}",
        *(f"BK{n},Alder,2026-11-11,{n},unknown" for n in range(2, 12)),
    )
    ready = Barrier(2)

    def work(conn: Conn) -> tuple[int, Counter[int]]:
        ready.wait(timeout=10)
        loaded = load_bank_file(conn, c, content).loaded
        ready.wait(timeout=10)
        return loaded, review.match_new_payments(conn, c)

    with ThreadPoolExecutor(2) as pool:
        (one, rules), (two, more) = pool.map(work, (app, ben))
    assert one + two == 11
    assert (rules + more)[1] == 1
    assert (rules + more).total() == 11
    assert (count(app, c, "cash"), count(app, c, "match")) == (11, 1)
    assert totals(app, c).off_by == 0


def test_two_people_repost_in_opposite_directions(app: Conn, ben: Conn, c: int) -> None:
    """Ana moves cash from one invoice to the other while Ben moves some back, 15 times.

    Each needs both invoices, in opposite orders. If a decision didn't take the lock for the whole
    copy first, each would hold one invoice and wait for the other.
    """
    ready = Barrier(2)
    pairs = [(queued(app, c, 100), queued(app, c, 100)) for _ in range(15)]
    for pair in pairs:
        for item, wrong in zip(pair, (INV, OTHER), strict=True):
            review.accept(app, c, item, 1, "clerk", [Applied(wrong, 100)], "by hand")
            review.disagree(app, c, item, 2, "clerk")

    def swap(conn: Conn, by: str, side: int) -> None:
        for pair in pairs:
            ready.wait(timeout=10)
            right = [Applied((OTHER, INV)[side], 100)]
            assert review.reverse_and_repost(conn, c, pair[side], 3, by, "wrong", right).saved

    with ThreadPoolExecutor(2) as pool:
        for done in [pool.submit(swap, app, "ana", 0), pool.submit(swap, ben, "ben", 1)]:
            done.result()
    assert (count(app, c, "match"), count(app, c, "reversal")) == (60, 30)
    assert (open_balance(app, c, INV), open_balance(app, c, OTHER)) == (48_500, 48_500)
