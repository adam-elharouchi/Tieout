"""Late corrections: credit, or cancel and reissue (DESIGN.md §3.3), against real Postgres."""

from datetime import date

import psycopg
import pytest

from tests.integration.books import new_copy, send_invoice
from tieout import review
from tieout.bank import COLUMNS, load_bank_file
from tieout.corrections import (
    proposal,
    queue_corrections,
    save_corrections,
    waiting_corrections,
)
from tieout.ledger.invariants import Totals, totals
from tieout.ledger.posting import PostingRefused, open_balance
from tieout.matching.evidence import invoice_states, saved_suggestions
from tieout.matching.rules import Applied, MissedTrip
from tieout.records import Correction

Conn = psycopg.Connection
INV = "INV-2610-C1-1"
NOV_20 = date(2026, 11, 20)


@pytest.fixture
def c(app: Conn) -> int:
    """Alder's invoice: $15,770, five trips at $415 and the rest."""
    copy_id = new_copy(app)
    app.execute("INSERT INTO customer_names VALUES (%s, 'Alder', 'C1')", (copy_id,))
    send_invoice(app, copy_id, INV, "C1", *[41_500] * 38)
    return copy_id


def miss(conn: Conn, c: int, *trips: int, number: str = INV, status: str = "missed") -> None:
    fixes = [
        Correction(f"{number}-{n}", None, None, None, status, "Bus broke down", "ops-1", NOV_20)
        for n in trips
    ]
    save_corrections(conn, c, fixes)


def pay(conn: Conn, c: int, cents: int, note: str, ref: str = "BK1") -> int:
    """Load one payment and match it. Returns its item."""
    line = f"{ref},Alder,2026-11-10,{cents},{note}"
    load_bank_file(conn, c, "\n".join([",".join(COLUMNS), line, ""]).encode())
    review.match_new_payments(conn, c)
    row = conn.execute(
        "SELECT item_id FROM payments WHERE copy_id = %s AND bank_ref = %s", (c, ref)
    ).fetchone()
    assert row is not None
    return row[0]


def fixes(conn: Conn, c: int) -> list[tuple[int, str, int]]:
    """Every correction item, with its state and round."""
    return conn.execute(
        "SELECT id, state, round FROM items WHERE copy_id = %s AND kind = 'correction' ORDER BY id",
        (c,),
    ).fetchall()


def test_unpaid_invoice_is_cancelled_and_reissued(app: Conn, c: int) -> None:
    miss(app, c, 1, 2, 3, 4, 5)
    assert queue_corrections(app, c) == 1
    [(item, _, _)] = fixes(app, c)
    found = proposal(app, c, item)
    assert found is not None
    assert (found.action, found.billed_cents, found.credit_cents) == ("reissue", 1_577_000, 207_500)

    review.accept_correction(app, c, item, 1, "clerk", "reissue", NOV_20)
    books = invoice_states(app, c)
    assert (books[INV].open_cents, books[f"{INV}R"].open_cents) == (0, 1_369_500)
    assert app.execute(
        "SELECT invoice_date FROM invoices WHERE copy_id = %s AND id = %s", (c, f"{INV}R")
    ).fetchone() == (NOV_20,)
    assert totals(app, c) == Totals(0, 0, 0, 1_369_500)
    assert queue_corrections(app, c) == 0
    assert fixes(app, c) == [(item, "posted", 2)]  # the cancelled invoice isn't queued again

    # Alder then pays the old number and the old amount.
    payment = pay(app, c, 1_577_000, INV)
    [(rule, s)] = saved_suggestions(app, c, payment)
    assert (rule, s.lines) == (2, (Applied(f"{INV}R", 1_369_500),))
    review.accept(app, c, payment, 1, "clerk", s.lines, s.reason, rule)
    assert totals(app, c) == Totals(1_577_000, 1_369_500, 207_500, 0)


def test_payment_that_already_suggests_the_credit_is_the_only_item(app: Conn, c: int) -> None:
    miss(app, c, 1, 2)
    payment = pay(app, c, 1_400_000, f"{INV} less 5 days")
    assert queue_corrections(app, c) == 0
    [(rule, s)] = saved_suggestions(app, c, payment)
    assert s.lines[0].credit_cents == 83_000
    review.accept(app, c, payment, 1, "clerk", s.lines, s.reason, rule)
    assert fixes(app, c) == []


@pytest.mark.parametrize("decision", ["reject", "accept without the credit"])
def test_payment_decided_without_the_credit_gives_it_an_item(
    app: Conn, c: int, decision: str
) -> None:
    miss(app, c, 1, 2)
    payment = pay(app, c, 1_400_000, INV)
    if decision == "reject":
        review.reject(app, c, payment, 1, "clerk")
    else:
        review.accept(app, c, payment, 1, "clerk", [Applied(INV, 1_400_000)], "no credit")
    [(item, state, _)] = fixes(app, c)
    found = proposal(app, c, item)
    assert found is not None
    assert (state, found.action, found.credit_cents) == ("queue", "credit", 83_000)
    before = open_balance(app, c, INV)
    review.accept_correction(app, c, item, 1, "clerk", "credit", NOV_20)
    assert before - open_balance(app, c, INV) == 83_000


def test_item_closes_when_its_trips_are_credited_elsewhere(app: Conn, c: int) -> None:
    miss(app, c, 1)
    payment = pay(app, c, 1_400_000, INV)
    review.reject(app, c, payment, 1, "clerk")
    lines = [Applied(INV, 1_400_000, (MissedTrip(f"{INV}-1", 41_500),))]
    review.accept(app, c, payment, 2, "clerk", lines, "by hand")
    [(item, state, round_no)] = fixes(app, c)
    assert (state, round_no) == ("posted", 2)
    closed = review.decision(app, c, item, 1)
    assert closed is not None
    assert (closed.kind, closed.by) == ("accept", "auto")


def test_credit_on_an_invoice_paid_in_full(app: Conn, c: int) -> None:
    pay(app, c, 1_577_000, INV)
    miss(app, c, 1, 2, 3, 4, 5)
    assert queue_corrections(app, c) == 1
    [(item, _, _)] = fixes(app, c)
    review.accept_correction(app, c, item, 1, "clerk", "credit", NOV_20)
    assert totals(app, c) == Totals(1_577_000, 1_369_500, 207_500, 0)

    # It was a mistake after all: disagree, then reverse.
    review.disagree(app, c, item, 2, "ben")
    review.reverse_and_repost(app, c, item, 3, "ben", "the buses did run")
    assert totals(app, c) == Totals(1_577_000, 1_577_000, 0, 0)
    assert fixes(app, c) == [(item, "reopened", 4)]


def test_payment_arriving_while_the_reissue_waits_turns_it_into_a_credit(app: Conn, c: int) -> None:
    miss(app, c, 1)
    queue_corrections(app, c)
    [(item, _, _)] = fixes(app, c)
    pay(app, c, 1_000_000, INV)
    with pytest.raises(PostingRefused, match="payment has arrived"):
        review.accept_correction(app, c, item, 1, "clerk", "reissue", NOV_20)
    assert fixes(app, c) == [(item, "queue", 1)]
    review.accept_correction(app, c, item, 1, "clerk", "credit", NOV_20)
    assert open_balance(app, c, INV) == 1_577_000 - 41_500


def test_no_trip_is_credited_twice(app: Conn, c: int) -> None:
    miss(app, c, 1)
    queue_corrections(app, c)
    assert queue_corrections(app, c) == 0  # still one item
    [(item, _, _)] = fixes(app, c)
    pay(app, c, 1_000_000, INV)
    review.accept_correction(app, c, item, 1, "clerk", "credit", NOV_20)
    again = review.accept_correction(app, c, item, 1, "clerk", "credit", NOV_20)
    assert not again.saved
    assert queue_corrections(app, c) == 0


def test_log_changed_back_closes_the_item(app: Conn, c: int) -> None:
    miss(app, c, 1)
    queue_corrections(app, c)
    app.execute(
        "INSERT INTO trip_corrections (copy_id, trip_id, correction_no, status, reason,"
        " corrected_by) VALUES (%s, %s, 2, 'ran', 'It ran late', 'ops-1')",
        (c, f"{INV}-1"),
    )
    queue_corrections(app, c)
    assert [state for _, state, _ in fixes(app, c)] == ["posted"]
    assert open_balance(app, c, INV) == 1_577_000


def test_every_trip_missed_cancels_with_no_new_invoice(app: Conn, c: int) -> None:
    send_invoice(app, c, "INV-2610-C1-2", "C1", 500)
    miss(app, c, 1, number="INV-2610-C1-2")
    queue_corrections(app, c)
    [(item, _, _)] = fixes(app, c)
    review.accept_correction(app, c, item, 1, "clerk", "reissue", NOV_20)
    assert invoice_states(app, c)["INV-2610-C1-2"].replaced_by is None
    assert fixes(app, c) == [(item, "posted", 2)]
    assert totals(app, c).receivable == 1_577_000


def test_a_reissue_cannot_be_reversed(app: Conn, c: int) -> None:
    miss(app, c, 1)
    queue_corrections(app, c)
    [(item, _, _)] = fixes(app, c)
    review.accept_correction(app, c, item, 1, "clerk", "reissue", NOV_20)
    with pytest.raises(PostingRefused, match="Correct the trip log"):
        review.disagree(app, c, item, 2, "ben")


def test_payment_arriving_second_hides_the_correction(app: Conn, c: int) -> None:
    miss(app, c, 1)
    queue_corrections(app, c)
    [(item, _, _)] = fixes(app, c)
    assert waiting_corrections(app, c) == [item]
    payment = pay(app, c, 1_000_000, INV)
    assert waiting_corrections(app, c) == []  # the payment's suggestion has the credit
    review.reject(app, c, payment, 1, "clerk")
    assert waiting_corrections(app, c) == [item]  # decided without it, so it's back


def test_another_missed_day_joins_the_waiting_payment(app: Conn, c: int) -> None:
    miss(app, c, 1)
    payment = pay(app, c, 1_000_000, INV)
    miss(app, c, 2)
    assert queue_corrections(app, c) == 0
    [(_, s)] = saved_suggestions(app, c, payment)
    assert s.lines[0].credit_cents == 83_000
