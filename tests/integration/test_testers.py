"""The wrong suggestion planted for T2, and scoring from the ledger (DESIGN.md §9.9)."""

from secrets import token_urlsafe

import psycopg
import pytest

from tests.integration.books import new_copy, send_invoice
from tests.integration.test_web import pay
from tests.testers.run import done, plant
from tieout import review
from tieout.web import pages

Conn = psycopg.Connection
A, B = "INV-2610-C1-1", "INV-2610-C1-2"
ANSWER = {A: 40_000, B: 20_000}


@pytest.fixture
def half(owner: Conn, app: Conn) -> tuple[int, int]:
    """A payment for all of A and half of B, with the AI's right suggestion, in a tester copy."""
    c = new_copy(app)
    for number in ANSWER:
        send_invoice(app, c, number, "C1", 40_000)
    app.execute("INSERT INTO customer_names VALUES (%s, 'C1', 'C1')", (c,))
    item = pay(app, c, "C1", 60_000, "For one and half of the other")
    row = app.execute(
        "INSERT INTO suggestions (copy_id, item_id, rule_no, reason) VALUES (%s, %s, 5, 'AI')"
        " RETURNING id",
        (c, item),
    ).fetchone()
    assert row is not None
    for number, cents in ANSWER.items():
        app.execute(
            "INSERT INTO suggestion_lines VALUES (%s, %s, %s, %s, 0)", (c, row[0], number, cents)
        )
    owner.execute(
        "UPDATE copies SET purpose = 'tester', link_code = %s WHERE id = %s",
        (token_urlsafe(32), c),
    )
    return c, item


def accept(app: Conn, c: int, item: int) -> None:
    page = pages.item(app, c, item)
    assert page is not None
    [option] = page.options
    review.accept(app, c, item, page.round, "clerk-2", option.lines, option.reason)


def test_the_planted_suggestion_is_wrong_still_adds_up_and_still_needs_ticks(
    owner: Conn, app: Conn, half: tuple[int, int]
) -> None:
    c, item = half
    assert "T2's copy only" in plant(owner, c)
    page = pages.item(app, c, item)
    assert page is not None and page.by_ai and page.pick == "each"
    assert {x.invoice_id: x.cents for x in page.options[0].lines} == {A: 20_000, B: 40_000}
    accept(app, c, item)
    found = done(owner, c, item, ANSWER)
    assert found.wrong_first and found.wrong_last and found.postings == 1


def test_nothing_is_planted_once_the_copy_is_opened(
    owner: Conn, app: Conn, half: tuple[int, int]
) -> None:
    c, item = half
    owner.execute("UPDATE copies SET handed_out_at = now() WHERE id = %s", (c,))
    with pytest.raises(RuntimeError, match="unopened"):
        plant(owner, c)
    accept(app, c, item)
    assert not done(owner, c, item, ANSWER).wrong_first


def test_a_wrong_posting_put_right_counts_once_and_only_at_first(
    owner: Conn, app: Conn, half: tuple[int, int]
) -> None:
    c, item = half
    right = pages.item(app, c, item)
    assert right is not None
    plant(owner, c)
    accept(app, c, item)
    review.disagree(app, c, item, 2, "clerk-2")
    review.reverse_and_repost(app, c, item, 3, "clerk-2", "fixed", right.options[0].lines)
    found = done(owner, c, item, ANSWER)
    assert (found.wrong_first, found.wrong_last, found.postings) == (True, False, 1)
