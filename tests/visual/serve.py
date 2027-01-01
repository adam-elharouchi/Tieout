"""The site on a throwaway database, for the screenshot loop. Nothing here touches your own data.

Port 5013 shows a month with something in every state, 5014 one whose totals don't tie, 5015 one
that keys.mjs can change, and 5016 what the public sees: the read-only month and private links.
"""

import json
import os
import tempfile
from datetime import date
from threading import Thread

import psycopg
from psycopg.conninfo import make_conninfo
from werkzeug.serving import make_server

from tieout import config, copies, review
from tieout.db.migrate import migrate
from tieout.run import run_month
from tieout.web.app import create_app
from tieout.web.pages import item, queue

DATABASE = "tieout_shots"
OCTOBER = (2026, 10)
Conn = psycopg.Connection


def fresh_database(name: str = DATABASE) -> None:
    owner = config.database_url()
    with psycopg.connect(owner, autocommit=True, connect_timeout=5) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
    for login in ("DATABASE_URL", "APP_DATABASE_URL", "EVAL_DATABASE_URL"):
        os.environ[login] = make_conninfo(os.environ[login], dbname=name)
    migrate(config.database_url(), config.app_database_url(), config.eval_database_url())


def month(conn: Conn) -> tuple[str, int]:
    name = run_month(7, date(*OCTOBER, 1)).copy_name
    row = conn.execute("SELECT id FROM copies WHERE name = %s", (name,)).fetchone()
    assert row is not None
    return name, row[0]


def find(conn: Conn, c: int, who: str) -> int:
    return next(r.id for r in queue(conn, c) if r.who == who)


def accept(conn: Conn, c: int, item_id: int, by: str) -> None:
    page = item(conn, c, item_id)
    assert page is not None
    [option] = page.options
    review.accept(conn, c, item_id, page.round, by, option.lines, option.reason)


def ai_suggestion(conn: Conn, c: int, item_id: int) -> None:
    """A fixed example, so the screenshot doesn't depend on which answers are saved."""
    if conn.execute(
        "SELECT 1 FROM suggestions WHERE copy_id = %s AND item_id = %s", (c, item_id)
    ).fetchone():
        return
    row = conn.execute(
        "INSERT INTO suggestions (copy_id, item_id, rule_no, reason) VALUES (%s, %s, 5, %s)"
        " RETURNING id",
        (
            c,
            item_id,
            "The note names Elm Court in full and half of Mill Pocket. Together that's exactly"
            " 53,520.00. Half of Mill Pocket, 25,580.00, stays open.",
        ),
    ).fetchone()
    assert row is not None
    for number, cents in (("INV-2610-C12-1", 2_794_000), ("INV-2610-C12-2", 2_558_000)):
        conn.execute(
            "INSERT INTO suggestion_lines VALUES (%s, %s, %s, %s, 0)", (c, row[0], number, cents)
        )


def lose_250(conn: Conn, c: int) -> None:
    """A bug: 250.00 leaves unapplied cash but lands in revenue."""
    wrong = find(conn, c, "No name")
    review.reject(conn, c, wrong, 1, "clerk-2")
    with conn.transaction():
        conn.execute(
            "WITH e AS (INSERT INTO ledger_entries (copy_id, kind, item_id, round, reason)"
            " VALUES (%(c)s, 'match', %(i)s, 1, 'bug') RETURNING id)"
            " INSERT INTO ledger_lines"
            " (copy_id, entry_id, line_no, account, debit_cents, credit_cents)"
            " SELECT %(c)s, e.id, v.* FROM e, (VALUES (1, 'unapplied_cash', 25000, 0),"
            " (2, 'route_revenue', 0, 25000)) AS v",
            {"c": c, "i": wrong},
        )


def main() -> None:
    config.app_database_url()  # loads .env, or stops here if it's missing
    os.chdir(tempfile.mkdtemp())  # the month's files go here, not in the project
    fresh_database()
    with psycopg.connect(config.app_database_url(), autocommit=True) as conn:
        everything, c = month(conn)
        off, broken = month(conn)
        changing, _ = month(conn)
        short = find(conn, c, "Umberleigh Valley Schools")
        found = {
            "queue": "/queue",
            "aging": "/aging",
            "scorecard": "/scorecard",
            "ledger": "/ledger",
            "item-short": f"/item/{short}",
            "edit-short": f"/item/{short}?edit=1",
        }
        for name, who in {
            "item-two-invoices": "Nettlecombe Unified District",
            "item-ai": "Coppervale Valley Schools",
            "item-no-suggestion": "No name",
            "item-other-customer": "Dunmerrow Township Schools",
            "item-late-correction": "Hazelfen Township Schools",
            "item-already-posted": "Gorseley Township Schools",
            "item-sent-back": "Birchgate Charter Group",
        }.items():
            found[name] = f"/item/{find(conn, c, who)}"
        found["edit-unknown-payer"] = found["item-no-suggestion"] + "?edit=1"
        found["edit-other-customer"] = found["item-other-customer"] + "?edit=1"
        ids = {name: int(path.split("/")[-1]) for name, path in found.items() if path[-1].isdigit()
               and "?" not in path}  # fmt: skip
        ai_suggestion(conn, c, ids["item-ai"])
        review.reject(conn, c, ids["item-no-suggestion"], 1, "clerk-2")
        accept(conn, c, ids["item-already-posted"], "clerk-2")
        accept(conn, c, ids["item-sent-back"], "clerk-2")
        review.disagree(conn, c, ids["item-sent-back"], 2, "clerk-3")
        undone = find(conn, broken, "Gorseley Township Schools")
        accept(conn, broken, undone, "clerk-2")
        review.disagree(conn, broken, undone, 2, "clerk-3")
        review.reverse_and_repost(
            conn, broken, undone, 3, "clerk-3", "clerk-3 found the posting was wrong"
        )
        lose_250(conn, broken)
        off_path = f"/item/{find(conn, broken, 'Umberleigh Valley Schools')}"
    screens = {n: f"http://127.0.0.1:5013{p}" for n, p in found.items()}
    screens["ledger-reversal"] = "http://127.0.0.1:5014/ledger"
    screens["item-totals-off"] = f"http://127.0.0.1:5014{off_path}"
    finished, _ = copies.make("read_only", 7, date(*OCTOBER, 1))
    _, code = copies.make("visitor", 7, date(*OCTOBER, 1))
    with psycopg.connect(config.app_database_url(), autocommit=True) as conn:
        row = conn.execute("SELECT id FROM copies WHERE name = %s", (finished,)).fetchone()
        assert row is not None
        waiting = find(conn, row[0], "Nettlecombe Unified District")
        done = conn.execute(
            "SELECT max(d.item_id) FROM decisions d JOIN payments p USING (copy_id, item_id)"
            " WHERE copy_id = %s AND decided_by = 'script'",
            row,
        ).fetchone()
        assert done is not None
        conn.execute("UPDATE copies SET handed_out_at = now() WHERE link_code = %s", (code,))
    public = "http://127.0.0.1:5016"
    screens |= {
        "public-queue": f"{public}/queue",
        "public-waiting": f"{public}/item/{waiting}",
        "public-decided": f"{public}/item/{done[0]}",
        "public-all-in-use": f"{public}/queue?full=1",
        "visitor-queue": f"{public}/t/{code}/queue",
        "wrong-link": f"{public}/t/nope/queue",
    }
    app = create_app(copy=everything)
    app.add_url_rule("/screens.json", view_func=lambda: json.dumps(screens), endpoint="screens")
    for port, name in ((5014, off), (5015, changing), (5016, None)):
        server = make_server("127.0.0.1", port, create_app(copy=name), threaded=True)
        Thread(target=server.serve_forever, daemon=True).start()
    make_server("127.0.0.1", 5013, app, threaded=True).serve_forever()


if __name__ == "__main__":
    main()
