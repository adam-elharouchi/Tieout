"""Rule 5 against the real database and a pretend AI service. No test calls the real one."""

import json
from collections.abc import Callable
from pathlib import Path

import httpx2
import psycopg
import pytest
from google import genai

from tests.integration.books import new_copy, send_invoice
from tieout import config
from tieout.bank import load_bank_file
from tieout.matching.evidence import saved_suggestions
from tieout.matching.suggest import Answer, Question, save_answer, use_saved_answers
from tieout.review import match_new_payments, reject
from tieout.suggest import SCHEMA, ask_missing, connect

Conn = psycopg.Connection
A, B, OTHER = "INV-2610-C1-1", "INV-2610-C1-2", "INV-2610-C2-1"
NOTE = "All of the first, half of the second"


@pytest.fixture
def c(app: Conn) -> int:
    c = new_copy(app)
    app.execute("INSERT INTO customer_names VALUES (%s, 'C1', 'C1')", (c,))
    send_invoice(app, c, A, "C1", 30_000)
    send_invoice(app, c, B, "C1", 50_000)
    send_invoice(app, c, OTHER, "C2", 25_000)
    return c


HEADER = "bank_ref,payer_name,paid_on,amount_cents,note\n"


def pay(app: Conn, c: int, *cents: int, note: str = NOTE) -> None:
    """Vague payments from C1, loaded and matched the usual way."""
    rows = "".join(f'REF-{n},C1,2026-11-0{n},{x},"{note}"\n' for n, x in enumerate(cents, start=1))
    load_bank_file(app, c, (HEADER + rows).encode())
    match_new_payments(app, c)


def counts(app: Conn, c: int) -> tuple[int, ...]:
    """Everything that would change if something were decided or posted."""
    row = app.execute(
        "SELECT (SELECT count(*) FROM decisions WHERE copy_id = %(c)s),"
        " (SELECT count(*) FROM ledger_entries WHERE copy_id = %(c)s),"
        " (SELECT count(*) FROM ledger_lines WHERE copy_id = %(c)s),"
        " (SELECT count(*) FROM items WHERE copy_id = %(c)s AND state = 'posted')",
        {"c": c},
    ).fetchone()
    assert row is not None
    return row


def ai(reply: Callable[[int, dict], httpx2.Response]) -> tuple[genai.Client, list[dict]]:
    """A real client whose requests go to reply(call number, request) instead of the internet."""
    calls: list[dict] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        calls.append(json.loads(request.content))
        return reply(len(calls), calls[-1])

    http = httpx2.Client(transport=httpx2.MockTransport(handle))
    return connect("test", http), calls


def message(text: str, stop: str = "completed") -> httpx2.Response:
    body = {
        "id": "x",
        "object": "interaction",
        "model": config.AI_MODEL,
        "status": stop,
        "created": "2026-12-30T00:00:00Z",
        "updated": "2026-12-30T00:00:00Z",
        "steps": [
            {"type": "thought", "signature": "x"},
            {"type": "model_output", "content": [{"type": "text", "text": text}]},
        ],
    }
    return httpx2.Response(200, json=body)


def right(_: int, request: dict) -> httpx2.Response:
    """All of A, and the rest on B."""
    cents = json.loads(request["input"])["amount_cents"]
    lines = [
        {"invoice_id": A, "amount_cents": 30_000},
        {"invoice_id": B, "amount_cents": cents - 30_000},
    ]
    return message(json.dumps({"invoices": lines, "quote": NOTE, "reason": "It says so."}))


def test_a_vague_payment_gets_a_suggestion_and_nothing_posts(
    app: Conn, c: int, tmp_path: Path
) -> None:
    pay(app, c, 55_000)
    before = counts(app, c)
    [question] = use_saved_answers(app, c, tmp_path).missing
    assert [x.invoice_id for x in question.invoices] == [A, B]  # never another customer's
    assert question.invoices[0].school == "Mill"

    client, calls = ai(right)
    assert ask_missing(client, [question], tmp_path) == ""
    assert calls[0]["model"] == "gemini-3.5-flash-lite"
    assert calls[0]["response_format"]["schema"] == SCHEMA
    assert calls[0]["store"] is False

    used = use_saved_answers(app, c, tmp_path)
    assert (used.suggested, used.failed, used.missing) == (1, 0, [])
    [item] = app.execute("SELECT id FROM items WHERE copy_id = %s", (c,)).fetchone() or ()
    [(rule, found)] = saved_suggestions(app, c, item)
    assert rule == 5
    assert {x.invoice_id: x.cents for x in found.lines} == {A: 30_000, B: 25_000}
    assert counts(app, c) == before

    again = use_saved_answers(app, c, tmp_path)
    assert (again.suggested, again.failed, again.missing) == (0, 0, [])


@pytest.mark.parametrize(
    "lines",
    [
        (("INV-2610-C1-9", 55_000),),  # invented
        ((OTHER, 25_000), (A, 30_000)),  # another customer's
        ((A, 30_000), (B, 24_999)),  # wrong sum
        ((A, 30_000), (B, 50_000)),  # wrong sum
    ],
)
def test_bad_answers_never_become_a_suggestion_or_a_posting(
    app: Conn, c: int, tmp_path: Path, lines: tuple[tuple[str, int], ...]
) -> None:
    pay(app, c, 55_000)
    before = counts(app, c)
    [question] = use_saved_answers(app, c, tmp_path).missing
    save_answer(question, Answer(lines, NOTE, "It says so."), "test", tmp_path)
    used = use_saved_answers(app, c, tmp_path)
    assert (used.suggested, used.failed, used.missing) == (0, 1, [])
    assert counts(app, c) == before
    row = app.execute("SELECT count(*) FROM suggestions WHERE copy_id = %s", (c,)).fetchone()
    assert row == (0,)


def test_a_second_run_asks_only_for_missing_answers(app: Conn, c: int, tmp_path: Path) -> None:
    """The service goes down on the third of four calls."""
    pay(app, c, 55_000, 56_000, 57_000, 58_000)
    missing = use_saved_answers(app, c, tmp_path).missing
    assert len(missing) == 4
    down = httpx2.Response(529, json={"error": {"code": 529, "message": "Overloaded"}})
    client, calls = ai(lambda n, request: right(n, request) if n < 3 else down)
    assert "529" in ask_missing(client, missing, tmp_path)
    assert len(calls) == 3  # it stopped, and nothing retried behind the limit's back

    used = use_saved_answers(app, c, tmp_path)
    assert used.suggested == 2
    client, calls = ai(right)
    assert ask_missing(client, used.missing, tmp_path) == ""
    assert len(calls) == 2
    assert use_saved_answers(app, c, tmp_path).missing == []


def questions(n: int) -> list[Question]:
    return [Question("C1", "2026-11-01", cents, NOTE, ()) for cents in range(1, n + 1)]


def test_it_stops_at_300_calls(tmp_path: Path) -> None:
    client, calls = ai(right)
    assert "300" in ask_missing(client, questions(301), tmp_path)
    assert len(calls) == len(list(tmp_path.glob("*.json"))) == 300


@pytest.mark.parametrize(
    "bad",
    [message("not json"), message("{}"), message("", "failed"), message('{"inv', "incomplete")],
)
def test_an_unreadable_answer_is_not_saved_and_the_next_one_is_still_asked(
    tmp_path: Path, bad: httpx2.Response
) -> None:
    client, calls = ai(lambda n, request: bad if n == 1 else right(n, request))
    assert ask_missing(client, questions(2), tmp_path) == ""
    assert len(calls) == 2
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_a_payment_someone_already_decided_is_left_alone(app: Conn, c: int, tmp_path: Path) -> None:
    pay(app, c, 55_000)
    [question] = use_saved_answers(app, c, tmp_path).missing
    save_answer(question, Answer(((A, 30_000), (B, 25_000)), NOTE, "Yes."), "test", tmp_path)
    [item] = app.execute("SELECT id FROM items WHERE copy_id = %s", (c,)).fetchone() or ()
    reject(app, c, item, 1, "clerk-1")
    used = use_saved_answers(app, c, tmp_path)
    assert (used.suggested, used.failed, used.missing) == (0, 0, [])


@pytest.mark.parametrize("status", [400, 403, 429, 500, 503])
def test_a_refused_call_is_tried_once_and_explained(tmp_path: Path, status: int) -> None:
    body = {"error": {"code": status, "message": "Not today"}}
    client, calls = ai(lambda n, request: httpx2.Response(status, json=body))
    assert "Not today" in ask_missing(client, questions(2), tmp_path)
    assert len(calls) == 1


def test_a_lost_connection_is_tried_once_and_explained(tmp_path: Path) -> None:
    def drop(n: int, request: dict) -> httpx2.Response:
        raise httpx2.ConnectError("no network")

    client, calls = ai(drop)
    assert ask_missing(client, questions(2), tmp_path) == "Couldn't reach the AI service."
    assert len(calls) == 1
