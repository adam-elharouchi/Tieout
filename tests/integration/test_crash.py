"""I4: kill a real process at every step of posting, restart, and it's posted exactly once (§7.2).

For each job, one process is killed after every single statement it sends, and one more after the
save but before anyone hears about it. A new process then does the same job again. The books must
end up identical to a run that was never interrupted.
"""

import json
import os
import signal
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import psycopg
import pytest

from tests.integration.books import land_payment, new_copy, send_invoice
from tests.integration.conftest import Urls
from tests.integration.crash_worker import BANK_FILE, INV, OTHER
from tieout import review
from tieout.bank import load_bank_file, partial_files
from tieout.corrections import queue_corrections, save_corrections
from tieout.ledger.invariants import totals
from tieout.matching.rules import Applied
from tieout.records import Correction

Conn = psycopg.Connection
Snapshot = dict[str, list[str]]
LAST = 10_000  # further than any job goes, so it stops after the save

# IDs differ between copies, so items are numbered from 1 in each copy. Times are left out.
PARTS = {
    "ledger": "SELECT e.kind, n.n, e.round, e.invoice_id, e.reason, jsonb_agg(to_jsonb(l)"
    " - 'copy_id' - 'entry_id' ORDER BY l.line_no) FROM ledger_entries e"
    " JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
    " LEFT JOIN numbered n ON n.id = e.item_id WHERE e.copy_id = %(c)s"
    " GROUP BY e.id, 1, 2, 3, 4, 5",
    "decisions": "SELECT n.n, d.round, d.kind, d.decided_by, d.rule_no FROM decisions d"
    " JOIN numbered n ON n.id = d.item_id WHERE d.copy_id = %(c)s",
    "items": "SELECT n.n, i.kind, i.state, i.round FROM items i JOIN numbered n USING (id)"
    " WHERE i.copy_id = %(c)s",
    "suggestions": "SELECT n.n, s.rule_no, s.reason FROM suggestions s"
    " JOIN numbered n ON n.id = s.item_id WHERE s.copy_id = %(c)s",
    "credited": "SELECT trip_id, released_by_entry_id IS NULL FROM credited_trips"
    " WHERE copy_id = %(c)s",
    "invoices": "SELECT id, invoice_date, replaces_id FROM invoices WHERE copy_id = %(c)s",
    "bank": "SELECT line_no, bank_ref, outcome FROM bank_lines WHERE copy_id = %(c)s"
    " AND bank_ref LIKE 'BK%%'",
}


def snapshot(conn: Conn, copy_id: int) -> Snapshot:
    numbered = (
        "WITH numbered AS (SELECT id, row_number() OVER (ORDER BY id) AS n FROM items"
        " WHERE copy_id = %(c)s) "
    )
    return {
        part: sorted(repr(row) for row in conn.execute(numbered + query, {"c": copy_id}))
        for part, query in PARTS.items()
    }


def books(conn: Conn) -> int:
    """C1 owes 900.00 in three trips, and C2 owes 500.00."""
    c = new_copy(conn)
    send_invoice(conn, c, INV, "C1", 30_000, 30_000, 30_000)
    send_invoice(conn, c, OTHER, "C2", 50_000)
    for payer, customer in (("Alder", "C1"), ("Birch", "C2")):
        conn.execute("INSERT INTO customer_names VALUES (%s, %s, %s)", (c, payer, customer))
    return c


def queued_payment(conn: Conn, c: int, cents: int) -> int:
    item = land_payment(conn, c, "C1", cents)
    conn.execute("UPDATE items SET state = 'queue' WHERE copy_id = %s AND id = %s", (c, item))
    return item


def miss_a_trip(conn: Conn, c: int) -> None:
    day = date(2026, 11, 20)
    fix = Correction(f"{INV}-1", None, None, None, "missed", "Bus broke down", "ops-1", day)
    save_corrections(conn, c, [fix])


def correction_item(conn: Conn, c: int) -> int:
    miss_a_trip(conn, c)
    assert queue_corrections(conn, c) == 1
    row = conn.execute(
        "SELECT id FROM items WHERE copy_id = %s AND kind = 'correction'", (c,)
    ).fetchone()
    assert row is not None
    return row[0]


def ready_to_accept(conn: Conn) -> tuple[int, int]:
    c = books(conn)
    miss_a_trip(conn, c)
    return c, queued_payment(conn, c, 60_000)


def ready_to_reissue(conn: Conn) -> tuple[int, int]:
    c = books(conn)
    return c, correction_item(conn, c)


def ready_to_credit(conn: Conn) -> tuple[int, int]:
    """Paid in full, so cash has to come off the invoice before the credit."""
    c = books(conn)
    paid = queued_payment(conn, c, 90_000)
    review.accept(conn, c, paid, 1, "clerk", [Applied(INV, 90_000)], "exact")
    return c, correction_item(conn, c)


def ready_to_repost(conn: Conn) -> tuple[int, int]:
    c = books(conn)
    item = queued_payment(conn, c, 50_000)
    review.accept(conn, c, item, 1, "clerk", [Applied(INV, 50_000)], "by hand")
    review.disagree(conn, c, item, 2, "ben")
    return c, item


def ready_to_match(conn: Conn) -> tuple[int, int]:
    c = books(conn)
    load_bank_file(conn, c, BANK_FILE)
    return c, 0


def ready_for_the_bank(conn: Conn) -> tuple[int, int]:
    return books(conn), 0


def start(urls: Urls, job: str, stop_at: int, work: list[tuple[int, int]]) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tests.integration.crash_worker",
            job,
            str(stop_at),
            json.dumps(work),
        ],
        env={**os.environ, "CRASH_TEST_URL": urls.app},
        stdout=subprocess.PIPE,
        text=True,
    )


def kill_at(urls: Urls, job: str, stop_at: int, work: tuple[int, int]) -> tuple[str, int]:
    """Wait for the process to reach the step, then kill it. Returns where it was."""
    with start(urls, job, stop_at, [work]) as process:
        try:
            assert process.stdout is not None
            where, _, step = process.stdout.readline().partition(" ")
        finally:
            process.send_signal(signal.SIGKILL)
        assert process.wait(timeout=10) == -signal.SIGKILL
    return where, int(step)


def crash_everywhere(
    urls: Urls, app: Conn, job: str, ready: Callable[[Conn], tuple[int, int]]
) -> tuple[list[Snapshot], Snapshot, Snapshot, list[str]]:
    """Kill a process after each statement, then after the save, and restart every one of them.

    Returns the books after each kill, the books before and after an uninterrupted run, and what
    the restarted process said for each one.
    """
    whole = ready(app)
    before = snapshot(app, whole[0])
    where, steps = kill_at(urls, job, LAST, whole)
    assert (where, steps > 5) == ("finished", True)
    after = snapshot(app, whole[0])
    assert after != before

    work = [ready(app) for _ in range(steps)]
    with ThreadPoolExecutor(6) as pool:
        stopped = list(pool.map(lambda n: kill_at(urls, job, n + 1, work[n]), range(steps)))
    assert stopped == [("stopped", n) for n in range(1, steps + 1)]
    killed = [snapshot(app, c) for c, _ in work]
    for c, _ in work:
        assert totals(app, c).off_by == 0

    # The whole run was also killed, after its save. It gets restarted with the rest.
    work.append(whole)
    killed.append(after)
    with start(urls, job, 0, work) as restarted:
        said, _ = restarted.communicate(timeout=60)
    assert restarted.returncode == 0
    for c, _ in work:
        assert snapshot(app, c) == after
        assert totals(app, c).off_by == 0
    return killed, before, after, json.loads(said)


@pytest.mark.parametrize(
    ("job", "ready"),
    [
        ("accept", ready_to_accept),
        ("reissue", ready_to_reissue),
        ("credit", ready_to_credit),
        ("repost", ready_to_repost),
    ],
)
def test_i4_killed_decision_posts_exactly_once(
    urls: Urls, app: Conn, job: str, ready: Callable[[Conn], tuple[int, int]]
) -> None:
    killed, before, after, said = crash_everywhere(urls, app, job, ready)
    # Killed before the commit: nothing at all was saved. Killed after it: everything was.
    assert killed[:-1] == [before] * (len(killed) - 1)
    assert killed[-1] == after
    assert said == ["saved"] * (len(killed) - 1) + ["already"]


def test_i4_killed_matching_run_posts_each_payment_once(urls: Urls, app: Conn) -> None:
    killed, _, after, _ = crash_everywhere(urls, app, "match", ready_to_match)
    posted = []
    for books_now in killed:
        for part, rows in books_now.items():
            if part != "items":  # nothing is there that a finished run wouldn't have
                assert Counter(rows) <= Counter(after[part])
        matches = sum(row.startswith("('match'") for row in books_now["ledger"])
        assert matches == sum("'posted'" in row for row in books_now["items"])
        assert matches == len(books_now["decisions"])
        posted.append(matches)
    assert posted == sorted(posted)
    assert set(posted) == {0, 1, 2}  # it was killed before, between and after the two matches


def test_i4_killed_bank_load_picks_up_where_it_stopped(urls: Urls, app: Conn) -> None:
    killed, _, after, _ = crash_everywhere(urls, app, "bank", ready_for_the_bank)
    seen = set()
    for books_now in killed:
        lines = len(books_now["bank"])
        cash = sum(row.startswith("('cash'") for row in books_now["ledger"])
        assert lines == cash  # each line has its payment and its posting, or has neither
        seen.add(lines)
    assert seen == {0, 1, 2, 3, 4}
    assert len(after["bank"]) == 4


def test_nothing_matches_until_a_killed_bank_load_is_finished(urls: Urls, app: Conn) -> None:
    c, _ = ready_for_the_bank(app)
    step = 0
    while not snapshot(app, c)["bank"]:
        step += 4
        kill_at(urls, "bank", step, (c, 0))
    [partial] = partial_files(app, c)
    assert (0 < partial.done < 4, partial.expected) == (True, 4)
    assert review.match_new_payments(app, c).total() == 0
    load_bank_file(app, c, BANK_FILE)
    assert partial_files(app, c) == []
    assert review.match_new_payments(app, c)[1] == 2
