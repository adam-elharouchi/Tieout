"""Run T1 to T5 and report the result (docs/sessions.md, DESIGN.md §9.4 to §9.9).

python -m tests.testers.run --practice               a throwaway database on this computer
python -m tests.testers.run --site https://...       the newest unopened tester copies there

DATABASE_URL has to be the owner login of that site's database: it reads the answer key to score
the run, and plants the one wrong suggestion in T2's copy. The site itself never gets either.
"""

import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from threading import Thread

import psycopg
from werkzeug.serving import make_server

from tests.testers.score import Done, Result, report
from tieout import config, copies
from tieout.ledger.invariants import problems
from tieout.money import dollars
from tieout.reports.times import middle
from tieout.web import pages
from tieout.web.app import create_app

Conn = psycopg.Connection
ROOT = Path(__file__).parents[2]
TESTERS = ("T1", "T2", "T3", "T4", "T5")
ITEMS = 20
PORT, PRACTICE = 5017, "tieout_practice"
NOTES = (
    "T1's script, and T3's to T5's corrections, take the right invoices from the answer key,"
    " so being right at the end is true by design.",
    "T5's mistakes are scripted too. T2 leaves the payments that have no suggestion.",
    "Exceptions are numbered by their place in the queue, 1 to 20.",
    "Right means the right invoices and cash amounts. Credits aren't scored.",
)


def first_items(conn: Conn, c: int) -> list[int]:
    return [row.id for row in pages.queue(conn, c)][:ITEMS]


def answers(conn: Conn, c: int) -> dict[int, dict[str, int]]:
    found: dict[int, dict[str, int]] = defaultdict(dict)
    for item_id, invoice, cents in conn.execute(
        "SELECT p.item_id, m.invoice_id, m.amount_cents FROM answer_key.matches m"
        " JOIN payments p ON p.copy_id = m.copy_id AND p.bank_ref = m.bank_ref"
        " WHERE m.copy_id = %s",
        (c,),
    ):
        found[item_id][invoice] = cents
    return found


def planned(conn: Conn, c: int) -> list[dict]:
    """The 20 items, each with its right answer and the suggestion that gives it, if any."""
    right = answers(conn, c)
    out = []
    for item_id in first_items(conn, c):
        page = pages.item(conn, c, item_id)
        assert page is not None
        match = [o.key for o in page.options
                 if {x.invoice_id: x.cents for x in o.lines} == right[item_id]]  # fmt: skip
        out.append({"id": item_id, "answer": right[item_id], "key": match[0] if match else None})
    return out


def plant(conn: Conn, c: int) -> str:
    """Turn one right AI suggestion into a wrong one that still adds up (§9.9).

    The payment is for all of one invoice and part of another. The planted suggestion swaps which
    one is paid in full. Only an unopened tester copy can be changed.
    """
    with conn.transaction():
        unopened = conn.execute(
            "SELECT 1 FROM copies WHERE id = %s AND purpose = 'tester' AND handed_out_at IS NULL"
            " FOR UPDATE",
            (c,),
        ).fetchone()
        if unopened is None:
            raise RuntimeError("Only an unopened tester copy can get the planted suggestion.")
        for place, item_id in enumerate(first_items(conn, c), 1):
            page = pages.item(conn, c, item_id)
            if page is None or not page.by_ai or len(page.options) != 1 or not page.payment:
                continue
            lines = {x.invoice_id: x.cents for x in page.options[0].lines}
            owes = {n: x.owes for n, x in pages.choosable(conn, c, item_id).items()}
            part = [n for n, cents in lines.items() if cents < owes[n]]
            if len(lines) != 2 or len(part) != 1:
                continue
            [full] = part
            [other] = lines.keys() - {full}
            rest = page.payment[2] - owes[full]
            if not 0 < rest < owes[other]:
                continue
            row = conn.execute(
                "UPDATE suggestions SET reason = %s"
                " WHERE copy_id = %s AND item_id = %s AND rule_no = 5 RETURNING id",
                (
                    f"The payment covers {full} in full for {dollars(owes[full])}. The rest,"
                    f" {dollars(rest)}, goes on {other}.",
                    c,
                    item_id,
                ),
            ).fetchone()
            assert row is not None
            for number, cents in ((full, owes[full]), (other, rest)):
                conn.execute(
                    "UPDATE suggestion_lines SET amount_cents = %s"
                    " WHERE copy_id = %s AND suggestion_id = %s AND invoice_id = %s",
                    (cents, c, row[0], number),
                )
            return (
                f"Planted in T2's copy only: a wrong AI suggestion on exception {place}, putting"
                f" {dollars(owes[full])} on {full} and {dollars(rest)} on {other}."
            )
    raise RuntimeError("None of the 20 items has a suggestion that can be planted wrong.")


def done(conn: Conn, c: int, item_id: int, answer: dict[str, int]) -> Done:
    """What the first decision posted, and what's posted now."""
    row = conn.execute(
        "SELECT min(round) FROM decisions"
        " WHERE copy_id = %s AND item_id = %s AND decided_by LIKE 'clerk-%%'",
        (c, item_id),
    ).fetchone()
    assert row is not None
    posted: dict[int, dict[str, int]] = defaultdict(dict)
    for round_no, invoice, cents in conn.execute(
        "SELECT e.round, l.invoice_id, l.credit_cents FROM ledger_entries e JOIN ledger_lines l"
        "   ON l.copy_id = e.copy_id AND l.entry_id = e.id AND l.account = 'accounts_receivable'"
        " WHERE e.copy_id = %s AND e.item_id = %s AND e.kind = 'match'",
        (c, item_id),
    ):
        posted[round_no][invoice] = cents
    first = None if row[0] is None else posted.get(row[0], {})
    final, _ = pages.live_lines(conn, c, item_id)
    # A posting that replaced a reversed one isn't a second posting, so reversals come off.
    undone = conn.execute(
        "SELECT count(*) FROM ledger_entries r JOIN ledger_entries e"
        "   ON e.copy_id = r.copy_id AND e.id = r.reverses_entry_id"
        " WHERE r.copy_id = %s AND e.item_id = %s AND e.kind = 'match'",
        (c, item_id),
    ).fetchone()
    assert undone is not None
    return Done(item_id, answer, first, final, len(posted) - undone[0])


def practice_site() -> str:
    """Five tester copies in a throwaway database, and the site on port 5017.

    The port is claimed first. A second run stops there, before it can reset the first one's
    database.
    """
    from tests.visual.serve import fresh_database

    try:
        claimed = socket.create_server(("127.0.0.1", PORT))
    except OSError:
        sys.exit(
            f"A practice run is already running, or something else is using port {PORT}."
            " Wait for it to finish, or press Ctrl+C in its window. Nothing was changed."
        )
    config.app_database_url()  # loads .env, or stops here if it's missing
    os.chdir(tempfile.mkdtemp())  # the month's files go here, not in the project
    fresh_database(PRACTICE)
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda _: copies.make("tester", 7, date(2026, 10, 1)), TESTERS))
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = make_server("127.0.0.1", PORT, create_app(), threaded=True, fd=claimed.fileno())
    Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{PORT}"


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.testers.run")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--practice", action="store_true")
    where.add_argument("--site", help="the live address")
    parser.add_argument("--only", default=",".join(TESTERS), help="for a run that broke: T3")
    parser.add_argument("--pause", type=int, help="T3's break in seconds (20 minutes, or 20 s)")
    args = parser.parse_args()
    names = [t for t in TESTERS if t in args.only.split(",")]
    pause = args.pause if args.pause is not None else 20 if args.practice else 1200
    site = practice_site() if args.practice else args.site.rstrip("/")
    now = datetime.now()
    folder = ROOT / "data" / "testers" / f"{now:%Y-%m-%d-%H%M%S}"
    folder.mkdir(parents=True)

    with psycopg.connect(config.database_url(), autocommit=True, connect_timeout=15) as conn:
        made = conn.execute(
            "SELECT id, name, link_code FROM copies WHERE purpose = 'tester'"
            " AND link_code IS NOT NULL AND handed_out_at IS NULL ORDER BY id DESC LIMIT %s",
            (len(names),),
        ).fetchall()[::-1]
        if len(made) < len(names):
            print(f"{len(names)} unopened tester copies are needed, and there are {len(made)}.")
            return 1
        right = {c: answers(conn, c) for c, _, _ in made}
        items = {c: planned(conn, c) for c, _, _ in made}
        planted = [plant(conn, c) for t, (c, _, _) in zip(names, made, strict=True) if t == "T2"]
    plan = {
        "site": site,
        "steps": str(folder / "steps.jsonl"),
        "pause": pause,
        "timeout": 15 if args.practice else 45,
        "testers": [
            {"name": t, "clerk": f"clerk-{t[1]}", "link": f"/t/{code}", "items": items[c]}
            for t, (c, _, code) in zip(names, made, strict=True)
        ],
    }
    ran = subprocess.run(  # the links go in on stdin, so they're not saved or listed
        ["node", "tests/testers/testers.mjs"], cwd=ROOT, input=json.dumps(plan), text=True
    )
    steps = [json.loads(s) for s in (folder / "steps.jsonl").read_text().splitlines()]

    results = []
    with psycopg.connect(config.database_url(), autocommit=True, connect_timeout=15) as conn:
        conn.execute("SET default_transaction_read_only = on")
        for t, (c, name, _) in zip(names, made, strict=True):
            mine = [s for s in steps if s["tester"] == t]
            ids = [i["id"] for i in items[c]]
            times = [x for x in copies.item_times(conn, c) if x.item_id in ids]
            results.append(
                Result(
                    t,
                    name,
                    any(s["step"] == "finished" for s in mine),
                    [done(conn, c, i, right[c][i]) for i in ids],
                    middle(x.to_first for x in times),
                    middle(x.to_last for x in times),
                    [
                        f"exception {ids.index(s['item']) + 1}, {s['note']}"
                        for s in mine
                        if s["step"] == "stuck"
                    ],
                    [p.text for p in problems(conn, c)],
                )
            )
    title = f"{'practice run' if args.practice else 'live site'}, {now:%Y-%m-%d %H:%M}"
    notes = [*planted, *NOTES, f"T3's break: {pause} seconds."]
    text = report(title, results, notes)
    (folder / "report.txt").write_text(text + "\n")
    print(text)
    print(f"\nEvery step: {folder.relative_to(ROOT)}/steps.jsonl")
    good = ran.returncode == 0 and all(r.finished and not r.problems for r in results)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
