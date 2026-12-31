"""The queue and item pages over HTTP (DESIGN.md §1.1, §7.4, §8.1, §8.2, §8.6, §10)."""

import html
import re
from collections.abc import Callable
from uuid import uuid4

import psycopg
import pytest
from flask.testing import FlaskClient
from psycopg.conninfo import make_conninfo
from werkzeug.test import TestResponse

from tests.integration.books import new_copy, new_item, send_invoice
from tests.integration.conftest import Urls
from tests.integration.test_ledger_check import bad_entry
from tieout import review
from tieout.bank import COLUMNS, load_bank_file
from tieout.corrections import queue_corrections
from tieout.ledger.invariants import problems
from tieout.ledger.posting import open_balance, post_cash
from tieout.web import app as web

Conn = psycopg.Connection
A, B, OTHER = "INV-2610-C1-1", "INV-2610-C1-2", "INV-2610-C2-1"
Visit = Callable[..., FlaskClient]


@pytest.fixture
def c(app: Conn) -> int:
    """C1 owes 1,000.00 on A (3 trips) and 500.00 on B. C2 owes 700.00."""
    copy_id = new_copy(app)
    send_invoice(app, copy_id, A, "C1", 40_000, 40_000, 20_000)
    send_invoice(app, copy_id, B, "C1", 50_000)
    send_invoice(app, copy_id, OTHER, "C2", 70_000)
    for customer in ("C1", "C2"):
        app.execute("INSERT INTO customer_names VALUES (%s, %s, %s)", (copy_id,) + (customer,) * 2)
    return copy_id


@pytest.fixture
def visit(app: Conn, c: int, urls: Urls) -> Visit:
    row = app.execute("SELECT name FROM copies WHERE id = %s", (c,)).fetchone()
    assert row is not None

    def as_clerk(name: str | None = "clerk-1") -> FlaskClient:
        client = web.create_app(urls.app, row[0]).test_client()
        if name:
            client.set_cookie("clerk", name)
        return client

    return as_clerk


def pay(conn: Conn, c: int, payer: str, amount: int, note: str = "") -> int:
    """Through the real loader and matcher. Returns the payment's item."""
    line = f"{uuid4().hex},{payer},2026-11-10,{amount},{note}"
    load_bank_file(conn, c, "\n".join([",".join(COLUMNS), line, ""]).encode())
    review.match_new_payments(conn, c)
    row = conn.execute("SELECT max(item_id) FROM payments WHERE copy_id = %s", (c,)).fetchone()
    assert row is not None
    return row[0]


def missed(conn: Conn, c: int, *trips: str) -> None:
    for trip in trips:
        conn.execute(
            "INSERT INTO trip_corrections (copy_id, trip_id, correction_no, status, reason,"
            " corrected_by) VALUES (%s, %s, 1, 'missed', 'No show', 'ops-1')",
            (c, trip),
        )


def text(response: TestResponse) -> str:
    plain = re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", response.text, flags=re.DOTALL)
    return re.sub(r"\s+", " ", html.unescape(plain))


def field(page: str, name: str) -> list[str]:
    return re.findall(rf'name="{name}" value="([^"]+)"', page)


def press(client: FlaskClient, item: int, what: str, **data: object) -> TestResponse:
    """Press a button on the page as it is now."""
    page = client.get(f"/item/{item}").text
    form = {"round": field(page, "round")[0], "option": (field(page, "option") or [""])[0]}
    return client.post(f"/item/{item}/{what}", data=form | data, follow_redirects=True)


def entries(conn: Conn, c: int) -> int:
    row = conn.execute("SELECT count(*) FROM ledger_entries WHERE copy_id = %s", (c,)).fetchone()
    assert row is not None
    return row[0]


def test_short_pay_from_the_queue_to_posted(app: Conn, c: int, visit: Visit) -> None:
    missed(app, c, f"{A}-1")
    item = pay(app, c, "C1", 50_000, f"{A}. Route C1 missed 2 days")
    clerk = visit()
    queue = text(clerk.get("/queue"))
    assert "1 item needs a decision by 5 p.m." in queue
    assert "500.00 short" in queue
    page = text(clerk.get(f"/item/{item}"))
    assert f"Apply 500.00 to {A} and credit 400.00 for the 1 trip that didn't run." in page
    assert "That leaves 100.00 open, because the trip log doesn't support the rest." in page
    assert "Missed ops-1" in page
    done = press(clerk, item, "accept")
    assert "Accepted by clerk-1" in text(done)
    assert "500.00 was applied and 400.00 was credited." in text(done)
    assert "Disagree" in text(done)
    assert open_balance(app, c, A) == 10_000
    assert "Nothing is waiting." in text(clerk.get("/queue"))
    assert problems(app, c) == []


def test_accept_exists_only_on_the_item_page(app: Conn, c: int, visit: Visit) -> None:
    pay(app, c, "C1", 50_000, A)
    assert "Accept" not in visit().get("/queue").text
    assert visit().post("/queue").status_code == 405


def test_nobody_decides_without_a_name(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    stranger = visit(None)
    page = stranger.get(f"/item/{item}").text
    assert "Who's deciding?" in html.unescape(page)
    assert all("disabled" in b for b in re.findall(r"<button[^>]*data-key[^>]*>", page))
    before = entries(app, c)
    assert press(stranger, item, "accept").status_code == 409
    for made_up in ("auto", "Jane", ""):
        assert stranger.post(f"/item/{item}/clerk", data={"clerk": made_up}).status_code == 400
        assert press(visit(made_up), item, "accept").status_code == 409
    assert entries(app, c) == before
    stranger.post(f"/item/{item}/clerk", data={"clerk": "clerk-4"})
    assert "Accepted by clerk-4" in text(press(stranger, item, "accept"))


def test_pressing_accept_twice_posts_once(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    clerk = visit()
    page = clerk.get(f"/item/{item}").text
    form = {"round": 1, "option": field(page, "option")[0]}
    pages = [clerk.post(f"/item/{item}/accept", data=form, follow_redirects=True) for _ in "12"]
    assert all("Accepted by clerk-1" in text(p) for p in pages)
    assert "decided this first" not in text(pages[1])
    assert open_balance(app, c, A) == 50_000


def test_the_second_person_sees_who_was_first(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    ana, ben = visit("clerk-1"), visit("clerk-2")
    stale = ben.get(f"/item/{item}").text
    press(ana, item, "accept")
    late = ben.post(
        f"/item/{item}/reject", data={"round": field(stale, "round")[0]}, follow_redirects=True
    )
    assert "clerk-1 decided this first. Nothing from you was saved." in text(late)
    assert "Accepted by clerk-1" in text(late)
    assert "Disagree" in text(late)


def test_accept_is_refused_if_the_suggestion_changed(app: Conn, c: int, visit: Visit) -> None:
    """Operations says a trip ran after all, so Accept would credit less than the page showed."""
    missed(app, c, f"{A}-1", f"{A}-3")
    item = pay(app, c, "C1", 30_000, A)
    clerk = visit()
    old = field(clerk.get(f"/item/{item}").text, "option")[0]
    app.execute(
        "INSERT INTO trip_corrections (copy_id, trip_id, correction_no, status, reason,"
        " corrected_by) VALUES (%s, %s, 2, 'ran', 'It ran', 'ops-1')",
        (c, f"{A}-3"),
    )
    answer = clerk.post(f"/item/{item}/accept", data={"round": 1, "option": old})
    assert answer.status_code == 409
    assert "This suggestion has changed since you opened it." in text(answer)
    assert "credit 400.00" in text(answer)
    assert open_balance(app, c, A) == 100_000


def test_rejected_items_stay_and_show_who_and_when(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "", 12_300)
    page = text(press(visit("clerk-3"), item, "reject"))
    assert "Rejected by clerk-3 on" in page
    queue = text(visit().get("/queue"))
    assert "Every item has a decision from today." in queue
    assert "No name and no note Rejected by clerk-3," in queue


def ai_suggestion(conn: Conn, c: int, item: int, lines: dict[str, int]) -> None:
    row = conn.execute(
        "INSERT INTO suggestions (copy_id, item_id, rule_no, reason)"
        " VALUES (%s, %s, 5, 'The note says so.') RETURNING id",
        (c, item),
    ).fetchone()
    assert row is not None
    for number, cents in lines.items():
        conn.execute(
            "INSERT INTO suggestion_lines VALUES (%s, %s, %s, %s, 0)", (c, row[0], number, cents)
        )


def test_an_ai_suggestion_needs_every_tick(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 60_000, "Half of one")
    ai_suggestion(app, c, item, {A: 40_000, B: 20_000})
    ai_suggestion(app, c, item, {A: 60_000})
    clerk = visit()
    page = clerk.get(f"/item/{item}").text
    assert "Suggested by AI" in page
    assert " checked" not in page
    one, two, other = field(page, "tick")
    before = entries(app, c)
    for ticks in ([], [one], [one, two, other], [f"x:{A}"]):
        assert press(clerk, item, "accept", tick=ticks).status_code == 409
    assert entries(app, c) == before
    assert "Accepted by clerk-1" in text(press(clerk, item, "accept", tick=[two, one]))
    assert open_balance(app, c, A) == 60_000
    assert open_balance(app, c, B) == 30_000


def test_two_invoices_for_one_amount_start_with_nothing_chosen(
    app: Conn, c: int, visit: Visit
) -> None:
    send_invoice(app, c, "INV-2609-C1-2", "C1", 50_000)
    item = pay(app, c, "C1", 50_000, B)
    clerk = visit()
    page = clerk.get(f"/item/{item}").text
    assert " checked" not in page
    [_, other] = field(page, "option")
    assert press(clerk, item, "accept", option="").status_code == 409
    press(clerk, item, "accept", option=other)
    assert open_balance(app, c, B) == 50_000
    assert open_balance(app, c, "INV-2609-C1-2") == 0


# Edit (§8.6)


def edit_page(client: FlaskClient, item: int) -> str:
    return client.get(f"/item/{item}?edit=1").text


def test_edit_offers_the_payers_own_invoices_and_the_named_one(
    app: Conn, c: int, visit: Visit
) -> None:
    send_invoice(app, c, "INV-2610-C2-9", "C2", 100)
    item = pay(app, c, "C1", 70_000, OTHER)
    clerk = visit()
    page = edit_page(clerk, item)
    assert re.findall(r'name="amount-([^"]+)"', page) == [A, B, OTHER]
    assert "C2, Mill" in text(clerk.get(f"/item/{item}?edit=1"))
    refused = press(clerk, item, "edit", **{"amount-INV-2610-C2-9": "1.00"})
    assert "can't be chosen" in text(refused)
    assert "Accepted" in text(press(clerk, item, "edit", **{f"amount-{OTHER}": "700.00"}))
    assert open_balance(app, c, OTHER) == 0
    assert problems(app, c) == []


def test_edit_offers_everything_for_an_unknown_payer(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "Nobody", 70_000)
    assert re.findall(r'name="amount-([^"]+)"', edit_page(visit(), item)) == [A, B, OTHER]


def test_trips_left_out_of_a_credit_go_back_in_the_queue(app: Conn, c: int, visit: Visit) -> None:
    missed(app, c, f"{A}-1", f"{A}-2")
    item = pay(app, c, "C1", 10_000, A)
    clerk = visit()
    page = edit_page(clerk, item)
    assert len(re.findall(r'name="trip"[^>]* checked', page)) == 2
    assert 'value="100.00"' in page
    press(clerk, item, "edit", **{f"amount-{A}": "100.00", "trip": [f"{A}-1"]})
    assert open_balance(app, c, A) == 50_000
    queue = text(clerk.get("/queue"))
    assert "Billed for 1 trip that didn't run" in queue
    assert "(400.00)" in queue


def test_a_wrong_edit_posts_nothing_and_keeps_what_was_typed(
    app: Conn, c: int, visit: Visit
) -> None:
    item = pay(app, c, "C1", 60_000)
    before = entries(app, c)
    answer = press(visit(), item, "edit", **{f"amount-{A}": "600.00", f"amount-{B}": "0.01"})
    assert answer.status_code == 409
    assert "add up to 600.01, but the payment is 600.00" in text(answer)
    assert 'value="0.01"' in answer.text
    assert entries(app, c) == before


def test_names_and_notes_from_the_bank_cannot_run_as_code(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "<script>x</script>", 100, "<img src=x>")
    for path in ("/queue", f"/item/{item}", f"/item/{item}?edit=1"):
        page = visit().get(path).text
        assert "<script>x" not in page
        assert "<img" not in page


# A second look (§7.4, §5.3)


def test_disagree_then_edit_reverses_and_reposts(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    press(visit("clerk-1"), item, "accept")
    ben = visit("clerk-2")
    assert "Is the posting above right?" in text(press(ben, item, "disagree"))
    assert "Posted, then sent back Sent back by clerk-2" in text(ben.get("/queue"))
    assert 'value="500.00"' in edit_page(ben, item)
    done = text(press(ben, item, "edit", **{f"amount-{B}": "500.00"}))
    assert "Accepted by clerk-1" in done
    assert "Sent back by clerk-2" in done
    assert "Reversed by clerk-2" in done
    assert (open_balance(app, c, A), open_balance(app, c, B)) == (100_000, 0)
    assert problems(app, c) == []


def test_disagree_then_keep_or_reverse(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    clerk = visit()
    press(clerk, item, "accept")
    press(clerk, item, "disagree")
    assert "Kept as posted by clerk-1" in text(press(clerk, item, "keep"))
    press(clerk, item, "disagree")
    assert "It went back in the queue." in text(press(clerk, item, "reverse"))
    assert open_balance(app, c, A) == 100_000
    assert "Choose invoices" in text(clerk.get(f"/item/{item}"))


# Late corrections (§3.3)


def test_late_correction_is_cancelled_and_sent_again(app: Conn, c: int, visit: Visit) -> None:
    missed(app, c, f"{A}-1")
    queue_corrections(app, c)
    clerk = visit()
    [item] = [int(i) for i in re.findall(r"/item/(\d+)", clerk.get("/queue").text)]
    page = text(clerk.get(f"/item/{item}"))
    assert f"Cancel {A} and send {A}R for 600.00, dated today." in page
    assert "Edit" not in page
    assert f"The invoice was cancelled and {A}R was sent." in text(press(clerk, item, "accept"))
    assert open_balance(app, c, f"{A}R") == 60_000


def test_late_correction_becomes_a_credit_once_a_payment_arrives(
    app: Conn, c: int, visit: Visit
) -> None:
    pay(app, c, "C1", 100_000, A)
    missed(app, c, f"{A}-1")
    queue_corrections(app, c)
    clerk = visit()
    [item] = [int(i) for i in re.findall(r"/item/(\d+)", clerk.get("/queue").text)]
    assert "400.00 of the cash on it goes back to unapplied cash" in text(
        clerk.get(f"/item/{item}")
    )
    assert "400.00 was credited." in text(press(clerk, item, "accept"))
    assert problems(app, c) == []


# When something is wrong (§10)


def test_nothing_can_post_while_the_totals_are_off(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    other = pay(app, c, "", 90_000)
    review.reject(app, c, other, 1, "clerk-2")
    bad_entry(app, c, "match", other, "unapplied_cash")
    clerk = visit()
    page = clerk.get(f"/item/{item}").text
    assert "OFF BY 250.00" in page
    assert "TIES" not in page
    [accept] = re.findall(r'<button[^>]*data-key="a"[^>]*>', page)
    assert "disabled" in accept
    assert "Nothing can post" in page[: page.index('data-key="a"')].rsplit("suggestion", 1)[1]
    before = entries(app, c)
    assert press(clerk, item, "accept").status_code == 409
    assert press(clerk, item, "edit", **{f"amount-{A}": "1.00"}).status_code == 409
    assert entries(app, c) == before


def test_a_partly_loaded_bank_file_shows_on_every_page(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    app.execute(
        "INSERT INTO bank_files (copy_id, content_sha256, expected_lines) VALUES (%s, 'x', 51)",
        (c,),
    )
    for path in ("/queue", f"/item/{item}"):
        assert "0 of 51 loaded" in text(visit().get(path))


def test_the_page_can_ask_whether_it_was_decided(app: Conn, c: int, visit: Visit) -> None:
    item = pay(app, c, "C1", 50_000, A)
    clerk, ask = visit(), f"/item/{item}/decided?round=1"
    assert clerk.get(ask).json == {"decided": False, "by": None}
    press(clerk, item, "accept")
    answer = clerk.get(ask)
    assert answer.json == {"decided": True, "by": "clerk-1"}
    assert answer.headers["Cache-Control"] == "no-store"


def test_when_the_database_is_down_the_page_says_so(urls: Urls) -> None:
    client = web.create_app(make_conninfo(urls.app, port=1), "any").test_client()
    assert client.get("/queue").status_code == 503
    answer = client.post("/item/1/accept", data={"round": 1})
    assert answer.status_code == 503
    assert "We don't know yet whether this posted." in text(answer)


def test_a_decision_that_takes_too_long_is_stopped_and_saves_nothing(
    app: Conn, c: int, visit: Visit, urls: Urls
) -> None:
    """The time limit has to end the first try before the page asks whether it posted."""
    item = pay(app, c, "C1", 50_000, A)
    form = {"round": 1, "option": field(visit().get(f"/item/{item}").text, "option")[0]}
    row = app.execute("SELECT name FROM copies WHERE id = %s", (c,)).fetchone()
    assert row is not None
    client = web.create_app(urls.app, row[0], limit="300ms").test_client()
    client.set_cookie("clerk", "clerk-1")
    with app.transaction():
        app.execute("SELECT 1 FROM items WHERE copy_id = %s AND id = %s FOR UPDATE", (c, item))
        answer = client.post(f"/item/{item}/accept", data=form)
    assert answer.status_code == 503
    assert visit().get(f"/item/{item}/decided?round=1").json == {"decided": False, "by": None}
    assert open_balance(app, c, A) == 100_000


def test_missing_items_and_a_payment_matching_has_not_seen(app: Conn, c: int, visit: Visit) -> None:
    clerk = visit()
    assert clerk.get("/item/999999999").status_code == 404
    pay(app, c, "C1", 50_000, A)
    app.execute(
        "INSERT INTO bank_lines SELECT copy_id, file_id, 2, 'x', payer_name, paid_on, 5, '',"
        " 'loaded' FROM bank_lines WHERE copy_id = %s",
        (c,),
    )
    item = new_item(app, c, "payment")
    app.execute(
        "INSERT INTO payments SELECT copy_id, %s, 'x', file_id, 2, customer_id FROM payments"
        " WHERE copy_id = %s",
        (item, c),
    )
    with app.transaction():
        post_cash(app, c, item)
    assert "Matching hasn't looked at this payment yet." in text(clerk.get(f"/item/{item}"))
