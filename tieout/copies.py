"""Make the copies people open: tester links, "Try it" copies and the read-only month (§9.2).

python -m tieout.copies make --purpose tester --count 5     prints one private link for each
python -m tieout.copies make --purpose read_only            the finished month on the public address
python -m tieout.copies top-up --to 20                      unused "Try it" copies
python -m tieout.copies off --copy NAME                     switches a link off
python -m tieout.copies times --copy NAME                   time per item (§9.4)
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from secrets import token_urlsafe

import psycopg

from tieout import config, review
from tieout.ledger.invariants import problems
from tieout.reports.times import ItemTime, report
from tieout.review import AUTO
from tieout.run import copy_id, run_month
from tieout.web import pages

SCRIPT = "script"  # who decided, in the finished month. No person did
Conn = psycopg.Connection


def make(purpose: str, seed: int, month: date) -> tuple[str, str | None]:
    """A new copy, ready to open. It gets its purpose last, so nobody is given half a month."""
    name = run_month(seed, month).copy_name
    with psycopg.connect(config.app_database_url(), autocommit=True, connect_timeout=5) as conn:
        c = copy_id(conn, name)
        if purpose == "read_only":
            finish(conn, c)
        if found := problems(conn, c):
            raise RuntimeError(f"{name} doesn't tie, so nobody can open it: {found[0].text}")
    code = None if purpose == "read_only" else token_urlsafe(32)
    with psycopg.connect(config.database_url(), connect_timeout=5) as owner:
        owner.execute(
            "UPDATE copies SET purpose = %s, link_code = %s WHERE id = %s", (purpose, code, c)
        )
    return name, code


def finish(conn: Conn, c: int) -> int:
    """Accept every item that has exactly one suggestion. The others stay in the queue."""
    accepted = 0
    corrections = []
    for row in pages.queue(conn, c):
        page = pages.item(conn, c, row.id)
        assert page is not None
        if page.action:
            corrections.append(row.id)
        elif len(page.options) == 1:
            [option] = page.options
            review.accept(conn, c, row.id, page.round, SCRIPT, option.lines, option.reason)
            accepted += 1
    for item_id in corrections:
        page = pages.item(conn, c, item_id)
        if page and page.waiting and page.action:
            review.accept_correction(
                conn, c, item_id, page.round, SCRIPT, page.action, date.today()
            )
            accepted += 1
    return accepted


def unused(conn: Conn) -> int:
    row = conn.execute(
        "SELECT count(*) FROM copies"
        " WHERE purpose = 'visitor' AND link_code IS NOT NULL AND handed_out_at IS NULL"
    ).fetchone()
    assert row is not None
    return row[0]


def item_times(conn: Conn, c: int) -> list[ItemTime]:
    """Every item a person decided, in the order it arrived."""
    return [
        ItemTime(*row)
        for row in conn.execute(
            "SELECT i.id, o.first_opened_at, min(d.decided_at), max(d.decided_at),"
            " i.state = 'reopened'"
            " FROM items i JOIN decisions d ON d.copy_id = i.copy_id AND d.item_id = i.id"
            " LEFT JOIN item_opens o ON o.copy_id = i.copy_id AND o.item_id = i.id"
            " WHERE i.copy_id = %s AND d.decided_by <> %s"
            " GROUP BY i.id, i.state, o.first_opened_at ORDER BY i.id",
            (c, AUTO),
        )
    ]


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tieout.copies")
    commands = parser.add_subparsers(dest="command", required=True)
    made = commands.add_parser("make", help="make copies for testers, or the read-only month")
    made.add_argument("--purpose", choices=("tester", "visitor", "read_only"), required=True)
    made.add_argument("--count", type=int, default=1)
    top = commands.add_parser("top-up", help='make "Try it" copies until this many are unused')
    top.add_argument("--to", type=int, default=20)
    for command in (made, top):
        command.add_argument("--seed", type=int, default=7)
        command.add_argument("--month", default="2026-10")
        command.add_argument("--at-once", type=int, default=1, help="copies to make together")
    for name, about in (("off", "switch a link off"), ("times", "time per item")):
        commands.add_parser(name, help=about).add_argument("--copy", required=True)
    args = parser.parse_args()

    if args.command in ("off", "times"):
        return off(args.copy) if args.command == "off" else times(args.copy)
    month = datetime.strptime(args.month, "%Y-%m").date()
    purpose, count = "visitor", 0
    if args.command == "make":
        purpose, count = args.purpose, args.count
    else:
        with psycopg.connect(config.app_database_url(), connect_timeout=5) as conn:
            count = max(0, args.to - unused(conn))
    failed = 0
    with ThreadPoolExecutor(max(1, args.at_once)) as pool:
        for done in as_completed(
            pool.submit(make, purpose, args.seed, month) for _ in range(count)
        ):
            # One failure doesn't hide the links of the copies that worked.
            if why := done.exception():
                failed += 1
                print(f"A copy failed: {why}", file=sys.stderr, flush=True)
                continue
            name, code = done.result()
            # A visitor's link is only given out by "Try it", so it isn't printed.
            print(f"{name}: {f'/t/{code}/' if purpose == 'tester' else purpose}", flush=True)
    made_count = count - failed
    print(f"{made_count} {'copy' if made_count == 1 else 'copies'} made.")
    return 1 if failed else 0


def off(name: str) -> int:
    with psycopg.connect(config.database_url(), connect_timeout=5) as owner:
        done = owner.execute(
            "UPDATE copies SET link_code = NULL WHERE name = %s AND link_code IS NOT NULL", (name,)
        ).rowcount
    print(f"{name}: the link is off." if done else f"{name} has no link that's on.")
    return 0 if done else 1


def times(name: str) -> int:
    with psycopg.connect(config.app_database_url(), connect_timeout=5) as conn:
        row = conn.execute("SELECT id FROM copies WHERE name = %s", (name,)).fetchone()
        if row is None:
            print(f"There's no copy named {name}.")
            return 1
        print(report(name, item_times(conn, row[0])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
