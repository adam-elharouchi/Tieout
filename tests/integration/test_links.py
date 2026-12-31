"""Private links, the read-only month, "Try it" and time per item (DESIGN.md §9.2, §9.4, §9.7)."""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_urlsafe
from threading import Barrier

import psycopg
import pytest
from flask.testing import FlaskClient

from tests.integration.books import new_copy, send_invoice
from tests.integration.conftest import Urls
from tests.integration.test_web import pay, text
from tieout import copies
from tieout.ledger.invariants import problems, totals
from tieout.web import app as web

Conn = psycopg.Connection
A = "INV-2610-C1-1"
NOTE = f"Invoice {A}"


@pytest.fixture
def site(urls: Urls, monkeypatch: pytest.MonkeyPatch) -> FlaskClient:
    monkeypatch.delenv("TIEOUT_COPY", raising=False)
    return web.create_app(urls.app).test_client()


@pytest.fixture(autouse=True)
def no_copies_left_over(owner: Conn) -> None:
    owner.execute("UPDATE copies SET link_code = NULL WHERE link_code IS NOT NULL")


def link(owner: Conn, app: Conn, purpose: str = "tester") -> tuple[int, int, str]:
    """A copy with one payment in its queue. Returns the copy, the item and the link."""
    c = new_copy(app)
    send_invoice(app, c, A, "C1", 40_000, 40_000)
    app.execute("INSERT INTO customer_names VALUES (%s, 'C1', 'C1')", (c,))
    item = pay(app, c, "C1", 60_000, NOTE)
    code = None if purpose == "read_only" else token_urlsafe(32)
    owner.execute(
        "UPDATE copies SET purpose = %s, link_code = %s WHERE id = %s", (purpose, code, c)
    )
    return c, item, f"/t/{code}"


def seen(app: Conn, c: int) -> tuple:
    """Everything a visit could change."""
    counts = app.execute(
        "SELECT (SELECT count(*) FROM decisions WHERE copy_id = %(c)s),"
        " (SELECT count(*) FROM ledger_entries WHERE copy_id = %(c)s),"
        " (SELECT count(*) FROM item_opens WHERE copy_id = %(c)s)",
        {"c": c},
    ).fetchone()
    assert counts is not None
    return counts


def option(page: str) -> str:
    [found] = re.findall(r'name="option" value="([^"]+)"', page)
    return found


# Links


def test_a_link_shows_its_own_copy_and_stays_on_it(
    owner: Conn, app: Conn, site: FlaskClient
) -> None:
    c, item, mine = link(owner, app)
    other, _, theirs = link(owner, app)
    site.set_cookie("clerk", "clerk-1")
    page = site.get(f"{mine}/item/{item}")
    assert page.status_code == 200
    links = re.findall(r'(?:href|action|data-item|data-ask)="(/[^"]*)"', page.text)
    assert links
    assert all(x.startswith(f"{mine}/") for x in links)
    done = site.post(f"{mine}/item/{item}/accept", data={"round": 1, "option": option(page.text)})
    assert done.status_code == 303
    assert done.location.startswith(f"{mine}/item/{item}")
    assert (seen(app, c)[0], seen(app, other)[0]) == (1, 0)
    assert site.get(f"{theirs}/item/{item}").status_code == 404  # an item from another copy


def test_a_wrong_link_shows_nothing(owner: Conn, app: Conn, site: FlaskClient) -> None:
    c, item, good = link(owner, app)
    waiting, _, not_given_out = link(owner, app, "visitor")
    off, _, switched_off = link(owner, app)
    owner.execute("UPDATE copies SET link_code = NULL WHERE id = %s", (off,))
    before = seen(app, c)
    code = good.removeprefix("/t/")
    wrong = ["/t/nope", "/t/", f"/t/{code[:-1]}", f"/t/{code}x", f"/t/{code.swapcase()}", "/t/%00"]
    for prefix in (*wrong, switched_off, not_given_out):
        for path in ("/queue", "/aging", "/aging.xlsx", "/scorecard", "/ledger", f"/item/{item}",
                     f"/item/{item}/decided?round=1"):  # fmt: skip
            page = site.get(prefix + path)
            assert page.status_code == 404, prefix + path
            assert "This link doesn't work" in text(page)
            assert "RECEIVED" not in page.text
            assert "<nav" not in page.text
        site.set_cookie("clerk", "clerk-1")
        for act in ("accept", "edit", "reject", "disagree", "keep", "reverse"):
            sent = site.post(f"{prefix}/item/{item}/{act}", data={"round": 1})
            assert sent.status_code == 404
    assert seen(app, c) == before
    row = app.execute("SELECT handed_out_at FROM copies WHERE id = %s", (waiting,)).fetchone()
    assert row == (None,)


def test_a_private_link_is_not_passed_on(owner: Conn, app: Conn, site: FlaskClient) -> None:
    _, _, mine = link(owner, app)
    headers = site.get(f"{mine}/queue").headers
    assert headers["Referrer-Policy"] == "same-origin"
    assert headers["X-Robots-Tag"] == "noindex"
    assert headers["Cache-Control"] == "no-store"


def test_a_testers_copy_is_handed_out_the_first_time_it_opens(
    owner: Conn, app: Conn, site: FlaskClient
) -> None:
    c, _, mine = link(owner, app)
    look = "SELECT handed_out_at FROM copies WHERE id = %s"
    assert app.execute(look, (c,)).fetchone() == (None,)
    site.get(f"{mine}/queue")
    first = app.execute(look, (c,)).fetchone()
    assert first != (None,)
    assert site.get(f"{mine}/queue").status_code == 200
    assert app.execute(look, (c,)).fetchone() == first


# The read-only month


def test_the_plain_address_shows_the_read_only_month_and_never_a_private_copy(
    owner: Conn, app: Conn, site: FlaskClient
) -> None:
    _, item, _ = link(owner, app, "read_only")
    link(owner, app)
    link(owner, app, "visitor")
    page = site.get(f"/item/{item}")
    assert page.status_code == 200
    assert "finished and read-only" in text(page)


def test_nothing_in_the_read_only_month_can_be_changed(
    owner: Conn, app: Conn, site: FlaskClient
) -> None:
    c, item, _ = link(owner, app, "read_only")
    before = seen(app, c)
    site.set_cookie("clerk", "clerk-1")
    for path in (f"/item/{item}", f"/item/{item}?edit=1"):
        page = site.get(path)
        assert "data-decision" not in page.text
        assert "Deciding as" not in page.text
        assert 'name="clerk"' not in page.text
    for act in ("accept", "edit", "reject", "disagree", "keep", "reverse"):
        sent = site.post(f"/item/{item}/{act}", data={"round": 1})
        assert sent.status_code == 403
        assert "nothing in it can be changed" in text(sent)
    assert seen(app, c) == before == (0, 2, 0)


def test_the_database_refuses_too(
    owner: Conn, app: Conn, urls: Urls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a page ever forgot to check, the connection still couldn't write."""
    c, item, _ = link(owner, app, "read_only")

    def careless(conn: Conn, copy_id: int, item_id: int) -> None:
        conn.execute(
            "INSERT INTO item_opens (copy_id, item_id) VALUES (%s, %s)", (copy_id, item_id)
        )

    monkeypatch.setattr(web.pages, "item", careless)
    flask = web.create_app(urls.app)
    flask.testing = True
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        flask.test_client().get(f"/item/{item}")
    assert seen(app, c)[2] == 0


def test_a_live_site_never_shows_a_month_made_on_a_mac(
    app: Conn, owner: Conn, urls: Urls, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner.execute("UPDATE copies SET purpose = 'tester' WHERE purpose = 'read_only'")
    new_copy(app)
    monkeypatch.delenv("TIEOUT_COPY", raising=False)
    assert web.create_app(urls.app).test_client().get("/queue").status_code == 200
    monkeypatch.setattr(web, "HERE", ())
    page = web.create_app(urls.app).test_client().get("/queue")
    assert page.status_code == 404
    assert "no month to show" in text(page)


# "Try it"


def test_try_it_gives_a_copy_and_pressing_again_returns_to_it(
    owner: Conn, app: Conn, site: FlaskClient, urls: Urls
) -> None:
    link(owner, app, "read_only")
    first, _, one = link(owner, app, "visitor")
    second, _, two = link(owner, app, "visitor")
    for _ in range(20):
        given = site.post("/try")
        assert (given.status_code, given.location) == (303, f"{one}/queue")
    assert "This copy is yours" in text(site.get(f"{one}/queue"))
    assert "Go back to your copy" in text(site.get("/queue"))
    assert copies.unused(app) == 1
    someone_else = web.create_app(urls.app).test_client()
    assert someone_else.post("/try").location == f"{two}/queue"


def test_an_empty_pool_shows_the_read_only_month(owner: Conn, app: Conn, site: FlaskClient) -> None:
    link(owner, app, "read_only")
    page = site.post("/try", follow_redirects=True)
    assert page.status_code == 200
    assert "Every copy is in use right now" in text(page)
    assert "RECEIVED" in page.text


def test_a_cookie_for_a_switched_off_copy_gets_a_new_one(
    owner: Conn, app: Conn, site: FlaskClient
) -> None:
    c, _, one = link(owner, app, "visitor")
    assert site.post("/try").location == f"{one}/queue"
    owner.execute("UPDATE copies SET link_code = NULL WHERE id = %s", (c,))
    _, _, two = link(owner, app, "visitor")
    assert site.post("/try").location == f"{two}/queue"


def test_a_made_up_cookie_cannot_open_a_testers_copy(
    owner: Conn, app: Conn, site: FlaskClient, urls: Urls
) -> None:
    _, _, tester = link(owner, app)
    for made_up in (tester.removeprefix("/t/"), "nope"):
        visitor = web.create_app(urls.app).test_client()
        visitor.set_cookie("try", made_up)
        assert "/t/" not in visitor.post("/try").location
    _, _, unused = link(owner, app, "visitor")
    site.set_cookie("try", tester.removeprefix("/t/"))
    assert site.post("/try").location == f"{unused}/queue"


def test_visitors_at_the_same_moment_never_share_a_copy(owner: Conn, app: Conn, urls: Urls) -> None:
    link(owner, app, "read_only")
    made = {f"{link(owner, app, 'visitor')[2]}/queue" for _ in range(6)}
    together = Barrier(8)
    flask = web.create_app(urls.app)

    def press(_: int) -> str:
        visitor = flask.test_client()
        together.wait(timeout=10)
        return visitor.post("/try").location

    with ThreadPoolExecutor(8) as pool:
        given = list(pool.map(press, range(8)))
    got = [x for x in given if x.startswith("/t/")]
    assert len(got) == len(set(got)) == 6
    assert set(got) == made
    assert [x for x in given if x not in got] == ["/queue?full=1"] * 2


# Time per item


def test_time_runs_from_the_first_open_to_the_first_and_last_decision(
    owner: Conn, app: Conn, site: FlaskClient
) -> None:
    c, item, mine = link(owner, app)
    site.set_cookie("clerk", "clerk-1")
    page = site.get(f"{mine}/item/{item}")
    look = "SELECT first_opened_at FROM item_opens WHERE copy_id = %s AND item_id = %s"
    opened = app.execute(look, (c, item)).fetchone()
    assert opened is not None
    site.get(f"{mine}/item/{item}")
    assert app.execute(look, (c, item)).fetchone() == opened

    site.post(f"{mine}/item/{item}/accept", data={"round": 1, "option": option(page.text)})
    [once] = copies.item_times(app, c)
    assert once.opened == opened[0]
    assert once.first == once.last
    site.post(f"{mine}/item/{item}/disagree", data={"round": 2})
    [back] = copies.item_times(app, c)
    assert back.unsettled
    site.post(f"{mine}/item/{item}/keep", data={"round": 3})
    [kept] = copies.item_times(app, c)
    assert not kept.unsettled
    assert kept.first == once.first < back.last < kept.last


# The command that makes them


@pytest.fixture
def command(urls: Urls, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", urls.owner)
    monkeypatch.setenv("APP_DATABASE_URL", urls.app)


def run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr("sys.argv", ["copies", *args])
    return copies.main()


@pytest.mark.usefixtures("command")
def test_the_finished_month_accepts_only_single_suggestions(
    app: Conn, evaluator: Conn, site: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run(monkeypatch, "make", "--purpose", "read_only") == 0
    row = app.execute("SELECT max(id) FROM copies").fetchone()
    assert row is not None
    c = row[0]
    by_script = app.execute(
        "SELECT i.kind, count(*) FROM decisions d JOIN items i"
        " ON i.copy_id = d.copy_id AND i.id = d.item_id"
        " WHERE d.copy_id = %s AND d.decided_by = 'script' GROUP BY 1 ORDER BY 1",
        (c,),
    ).fetchall()
    assert sorted(n for _, n in by_script) == [3, 19]
    wrong = evaluator.execute(
        "SELECT count(*) FROM ledger_entries e JOIN ledger_lines l"
        " ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        " JOIN payments p ON p.copy_id = e.copy_id AND p.item_id = e.item_id"
        " WHERE e.copy_id = %s AND e.kind = 'match' AND l.invoice_id IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM answer_key.matches m WHERE m.copy_id = e.copy_id"
        "   AND m.bank_ref = p.bank_ref AND m.invoice_id = l.invoice_id"
        "   AND m.amount_cents = l.credit_cents)",
        (c,),
    ).fetchone()
    assert wrong == (0,)
    assert problems(app, c) == []
    page = site.get("/queue")
    assert "6 items are still waiting for a person" in text(page)
    assert totals(app, c).off_by == 0


@pytest.mark.usefixtures("command")
def test_the_command_makes_tops_up_and_switches_off(
    app: Conn,
    site: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run(monkeypatch, "make", "--purpose", "tester") == 0
    printed = capsys.readouterr().out
    [(name, address)] = re.findall(r"^(.+): (/t/\S{43}/)$", printed, re.MULTILINE)
    assert "28 items need a decision" in text(site.get(f"{address}queue"))
    assert run(monkeypatch, "off", "--copy", name) == 0
    assert site.get(f"{address}queue").status_code == 404
    assert run(monkeypatch, "off", "--copy", name) == 1

    assert run(monkeypatch, "top-up", "--to", "1") == 0
    assert "/t/" not in capsys.readouterr().out  # a visitor's link is only given out by "Try it"
    assert run(monkeypatch, "top-up", "--to", "1") == 0
    assert "0 copies made." in capsys.readouterr().out
    assert copies.unused(app) == 1
    assert run(monkeypatch, "times", "--copy", name) == 0
    assert "Simulated testers" in capsys.readouterr().out


@pytest.mark.usefixtures("command")
def test_copies_made_at_the_same_moment_are_whole_and_separate(
    app: Conn,
    site: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = ("make", "--purpose", "tester", "--count", "3", "--at-once", "3")
    assert run(monkeypatch, *args) == 0
    made = re.findall(r"^(.+): (/t/\S{43}/)$", capsys.readouterr().out, re.MULTILINE)
    assert len(dict(made)) == len({address for _, address in made}) == 3
    for _, address in made:
        assert "28 items need a decision" in text(site.get(f"{address}queue"))


def test_one_failed_copy_does_not_hide_the_other_links(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = iter([RuntimeError("no database"), ("month #2", "x" * 43)])

    def make(*_: object) -> tuple[str, str]:
        found = next(calls)
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(copies, "make", make)
    assert run(monkeypatch, "make", "--purpose", "tester", "--count", "2") == 1
    printed = capsys.readouterr()
    assert f"month #2: /t/{'x' * 43}/\n1 copy made." in printed.out
    assert "A copy failed: no database" in printed.err
