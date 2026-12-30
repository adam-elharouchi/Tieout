"""Check the ledger, or undo a posting that broke it (DESIGN.md §10).

python -m tieout.ledger check
python -m tieout.ledger check --copy "seed-7-2026-10 #3"
python -m tieout.ledger fix --copy NAME --entry 123 --by adam --reason "What went wrong"
"""

import argparse
import sys

import psycopg

from tieout import config
from tieout.ledger.invariants import problems, totals
from tieout.ledger.posting import PostingRefused
from tieout.money import dollars
from tieout.review import fix_posting


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tieout.ledger")
    commands = parser.add_subparsers(dest="command", required=True)
    check_args = commands.add_parser("check", help="check that every total ties")
    check_args.add_argument("--copy", help="one copy's name. Without it, every copy is checked")
    fix_args = commands.add_parser("fix", help="reverse a broken posting and reopen its item")
    for name in ("copy", "by", "reason"):
        fix_args.add_argument(f"--{name}", required=True)
    fix_args.add_argument("--entry", type=int, required=True)
    args = parser.parse_args()
    if args.command == "check":
        with psycopg.connect(config.app_database_url(), autocommit=True, connect_timeout=5) as conn:
            return check(conn, args.copy)
    with psycopg.connect(config.database_url(), autocommit=True, connect_timeout=5) as conn:
        return fix(conn, args.copy, args.entry, args.by, args.reason)


def check(conn: psycopg.Connection, only: str | None = None) -> int:
    """Print what's wrong. Returns the exit code: 0 only if every copy ties."""
    copies = conn.execute(
        "SELECT id, name FROM copies WHERE %(n)s::text IS NULL OR name = %(n)s ORDER BY id",
        {"n": only},
    ).fetchall()
    if not copies:
        print("There's nothing to check. No copy was found.")
        return 1
    bad = 0
    for copy_id, name in copies:
        found = problems(conn, copy_id)
        bad += bool(found)
        ar = dollars(totals(conn, copy_id).receivable)
        print(f"{name}: {'BROKEN' if found else 'TIES'} · accounts receivable {ar}")
        for problem in found:
            print(f"  {problem.rule}: {problem.text}")
    print(f"{len(copies) - bad} of {len(copies)} copies tie.")
    return 1 if bad else 0


def fix(conn: psycopg.Connection, name: str, entry_id: int, by: str, reason: str) -> int:
    row = conn.execute("SELECT id FROM copies WHERE name = %s", (name,)).fetchone()
    if row is None:
        print(f"There's no copy named {name}.")
        return 1
    try:
        entries = fix_posting(conn, row[0], entry_id, by, reason)
    except PostingRefused as why:
        print(f"Nothing was changed. {why}")
        return 1
    print(f"Reversed {', '.join(map(str, entries))}. The item is back in the queue.")
    return check(conn, name)


if __name__ == "__main__":
    sys.exit(main())
