"""Ledger posting and reversal (DESIGN.md §5), against real Postgres."""

from collections import Counter

import psycopg
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from psycopg import errors

from tests.integration.books import decide, land_payment, new_copy, new_item, send_invoice
from tests.integration.conftest import Urls
from tieout.ledger.invariants import Totals, totals
from tieout.ledger.posting import (
    PostingRefused,
    open_balance,
    post_cash,
    post_credit,
    post_match,
    post_unapply,
    reverse,
    unapplied_on,
)

Conn = psycopg.Connection


def entry_lines(conn: Conn, copy: int, entry: int) -> list[tuple[object, ...]]:
    return conn.execute(
        "SELECT account, customer_id, invoice_id, debit_cents, credit_cents FROM ledger_lines"
        " WHERE copy_id = %s AND entry_id = %s ORDER BY line_no",
        (copy, entry),
    ).fetchall()


def match(conn: Conn, copy: int, item: int, applied: dict[str, int]) -> int:
    with conn.transaction():
        return post_match(conn, copy, item, decide(conn, copy, item), applied, "note")


def credit(conn: Conn, copy: int, item: int, invoice: str, trips: list[str]) -> int:
    with conn.transaction():
        return post_credit(conn, copy, item, decide(conn, copy, item), invoice, trips, "missed")


# The cases in the §5.2 table, with its amounts.


def test_full_payment(app: Conn) -> None:
    c = new_copy(app)
    sent = send_invoice(app, c, "INV", "C1", 12_870_000)
    assert entry_lines(app, c, sent) == [
        ("accounts_receivable", "C1", "INV", 12_870_000, 0),
        ("route_revenue", "C1", None, 0, 12_870_000),
    ]
    item = land_payment(app, c, "C1", 12_870_000)
    assert totals(app, c) == Totals(12_870_000, 0, 12_870_000, 12_870_000)
    posted = match(app, c, item, {"INV": 12_870_000})
    assert entry_lines(app, c, posted) == [
        ("unapplied_cash", "C1", None, 12_870_000, 0),
        ("accounts_receivable", "C1", "INV", 0, 12_870_000),
    ]
    assert totals(app, c) == Totals(12_870_000, 12_870_000, 0, 0)


def test_short_payment_with_a_credit(app: Conn) -> None:
    c = new_copy(app)
    send_invoice(app, c, "INV", "C1", *[44_000] * 108)
    item = land_payment(app, c, "C1", 4_580_000)
    match(app, c, item, {"INV": 4_580_000})
    assert open_balance(app, c, "INV") == 172_000
    posted = credit(app, c, item, "INV", ["INV-1", "INV-2"])
    assert entry_lines(app, c, posted) == [
        ("billing_credits", "C1", None, 88_000, 0),
        ("accounts_receivable", "C1", "INV", 0, 88_000),
    ]
    assert open_balance(app, c, "INV") == 84_000
    assert totals(app, c).off_by == 0


def test_overpayment_stays_unapplied(app: Conn) -> None:
    c = new_copy(app)
    send_invoice(app, c, "INV", "C1", 2_478_000)
    item = land_payment(app, c, "C1", 2_597_500)
    match(app, c, item, {"INV": 2_478_000})
    assert unapplied_on(app, c, item) == 119_500
    assert totals(app, c) == Totals(2_597_500, 2_478_000, 119_500, 0)


def test_unidentified_payment(app: Conn) -> None:
    c = new_copy(app)
    land_payment(app, c, None, 2_313_648)
    assert totals(app, c) == Totals(2_313_648, 0, 2_313_648, 0)


def test_wrong_customer_is_reversed_and_reposted(app: Conn) -> None:
    c = new_copy(app)
    send_invoice(app, c, "COPPER", "C1", 12_870_000)
    send_invoice(app, c, "DUNMERE", "C2", 12_870_000)
    item = land_payment(app, c, "C1", 12_870_000)
    wrong = match(app, c, item, {"DUNMERE": 12_870_000})
    before = entry_lines(app, c, wrong)
    with app.transaction():
        undone = reverse(app, c, wrong, "Copper's payment", decide(app, c, item, "reverse"))
    match(app, c, item, {"COPPER": 12_870_000})

    assert entry_lines(app, c, wrong) == before
    assert entry_lines(app, c, undone) == [
        ("unapplied_cash", "C1", None, 0, 12_870_000),
        ("accounts_receivable", "C2", "DUNMERE", 12_870_000, 0),
    ]
    assert (open_balance(app, c, "COPPER"), open_balance(app, c, "DUNMERE")) == (0, 12_870_000)
    assert totals(app, c).off_by == 0


def test_credit_on_a_paid_invoice_needs_cash_taken_off_first(app: Conn) -> None:
    c = new_copy(app)
    send_invoice(app, c, "INV", "C1", 40_000, 40_000)
    match(app, c, land_payment(app, c, "C1", 80_000), {"INV": 80_000})
    fix = new_item(app, c, "correction")
    with pytest.raises(PostingRefused, match="more than it owes"):
        credit(app, c, fix, "INV", ["INV-1"])
    with app.transaction():
        n = decide(app, c, fix)
        post_unapply(app, c, fix, n, "INV", 40_000, "credit follows")
        post_credit(app, c, fix, n, "INV", ["INV-1"], "missed")
    assert totals(app, c) == Totals(80_000, 40_000, 40_000, 0)


# What gets refused. Nothing may be left behind.


@pytest.mark.parametrize(
    ("applied", "why"),
    [
        ({"INV": 60_000}, "more than it owes"),
        ({"INV": 50_000, "INV2": 30_000}, "more than the payment has left"),
        ({"NOPE": 100}, "no invoice NOPE"),
        ({}, "at least one invoice"),
    ],
)
def test_bad_match_is_refused(app: Conn, applied: dict[str, int], why: str) -> None:
    c = new_copy(app)
    send_invoice(app, c, "INV", "C1", 50_000)
    send_invoice(app, c, "INV2", "C1", 50_000)
    item = land_payment(app, c, "C1", 70_000)
    before = totals(app, c)
    with pytest.raises(PostingRefused, match=why):
        match(app, c, item, applied)
    assert totals(app, c) == before
    assert decide(app, c, item) == 1  # the refused decision went too


def test_trip_is_credited_once_until_the_credit_is_reversed(app: Conn) -> None:
    c = new_copy(app)
    send_invoice(app, c, "INV", "C1", 40_000, 40_000)
    fix = new_item(app, c, "correction")
    first = credit(app, c, fix, "INV", ["INV-1"])
    with pytest.raises(errors.UniqueViolation, match="one_credit_per_trip"):
        credit(app, c, fix, "INV", ["INV-1"])
    with app.transaction():
        reverse(app, c, first, "log was right")
    credit(app, c, fix, "INV", ["INV-1"])
    assert open_balance(app, c, "INV") == 40_000


def test_credit_only_covers_trips_on_that_invoice(app: Conn) -> None:
    c = new_copy(app)
    send_invoice(app, c, "INV", "C1", 40_000)
    send_invoice(app, c, "INV2", "C1", 40_000)
    fix = new_item(app, c, "correction")
    with pytest.raises(PostingRefused, match="billed on INV"):
        credit(app, c, fix, "INV", ["INV-1", "INV2-1"])


def test_entry_is_reversed_once_and_a_reversal_never(app: Conn) -> None:
    c = new_copy(app)
    sent = send_invoice(app, c, "INV", "C1", 40_000)
    with app.transaction():
        undone = reverse(app, c, sent, "wrong")
    for entry, why in ((sent, "already reversed"), (undone, "can't be reversed")):
        with pytest.raises(PostingRefused, match=why), app.transaction():
            reverse(app, c, entry, "again")


def test_posting_needs_a_transaction(app: Conn) -> None:
    c = new_copy(app)
    item = land_payment(app, c, "C1", 100)
    with pytest.raises(RuntimeError, match="open transaction"):
        post_cash(app, c, item)


# I1 and I2, whatever happens in whatever order.

OPERATIONS = st.lists(
    st.one_of(
        st.tuples(st.just("pay"), st.integers(1, 900), st.booleans()),
        st.tuples(
            st.just("match"),
            st.integers(0, 9),
            st.dictionaries(st.integers(0, 2), st.integers(1, 500), min_size=1),
        ),
        st.tuples(st.just("credit"), st.integers(0, 2), st.integers(1, 3)),
        st.tuples(st.just("unapply"), st.integers(0, 2), st.integers(1, 500)),
        st.tuples(st.just("reverse"), st.integers(0, 30), st.just(0)),
    ),
    min_size=4,
    max_size=14,
)


@settings(max_examples=60, deadline=None)
@given(OPERATIONS)
def test_i1_i2_hold_after_any_sequence(urls: Urls, operations: list[tuple]) -> None:
    """A small model says what each posting should do, or that it should be refused."""
    with psycopg.connect(urls.app, autocommit=True) as conn:
        c = new_copy(conn)
        names = ["INV0", "INV1", "INV2"]
        effects: dict[int, tuple[Counter, frozenset]] = {}
        balance: Counter = Counter()
        credited: set[str] = set()
        reversed_: set[int] = set()
        for name, customer in zip(names, ("C1", "C1", "C2"), strict=True):
            entry = send_invoice(conn, c, name, customer, 100, 200, 300)
            effects[entry] = (Counter({name: 600}), frozenset())
            balance[name] += 600
        payments: list[int] = []
        received = 0

        # Start with a payment and a match, so there's always cash that could be taken off.
        opening = [("pay", 900, True), ("match", 0, {0: 300})]
        for kind, a, b in opening + operations:
            trips: frozenset = frozenset()
            legal = True
            if kind == "pay":
                payments.append(land_payment(conn, c, "C1" if b else None, a))
                balance[payments[-1]] += a
                received += a
                continue
            item = new_item(conn, c, "correction")
            if kind == "match":
                if not payments:
                    continue
                item = payments[a % len(payments)]
                applied = {names[i]: cents for i, cents in b.items()}
                change = Counter({name: -cents for name, cents in applied.items()})
                change[item] = -sum(applied.values())
                change.update({f"cash {name}": cents for name, cents in applied.items()})
            elif kind == "credit":
                trips = frozenset({f"{names[a]}-{b}"})
                change = Counter({names[a]: -100 * b})
                legal = not trips & credited
            elif kind == "unapply":
                change = Counter({names[a]: b, f"cash {names[a]}": -b, item: b})
            else:
                target = sorted(effects)[a % len(effects)]
                change = Counter({k: -v for k, v in effects[target][0].items()})
                legal = target not in reversed_
            after = Counter(balance)
            after.update(change)
            legal = legal and min(after.values()) >= 0

            try:
                with conn.transaction():
                    if kind == "match":
                        n = decide(conn, c, item)
                        entry = post_match(conn, c, item, n, applied, "why")
                    elif kind == "credit":
                        n = decide(conn, c, item)
                        entry = post_credit(conn, c, item, n, names[a], trips, "why")
                    elif kind == "unapply":
                        n = decide(conn, c, item)
                        entry = post_unapply(conn, c, item, n, names[a], b, "why")
                    else:
                        entry = reverse(conn, c, target, "why")
                posted = True
            except (PostingRefused, errors.UniqueViolation):
                posted = False
            assert posted == legal, (kind, a, b)
            if posted:
                balance = after
                if kind == "reverse":
                    reversed_.add(target)
                    credited -= effects[target][1]
                else:
                    effects[entry] = (change, trips)
                    credited |= trips

        found = totals(conn, c)
        assert found.off_by == 0
        assert found.received == received
        assert found.applied == sum(balance[f"cash {name}"] for name in names)
        assert found.receivable == sum(balance[name] for name in names)
        assert [open_balance(conn, c, name) for name in names] == [balance[n] for n in names]
        assert (
            conn.execute(
                "SELECT sum(debit_cents) - sum(credit_cents) FROM ledger_lines WHERE copy_id = %s"
                " GROUP BY entry_id HAVING sum(debit_cents) <> sum(credit_cents)",
                (c,),
            ).fetchall()
            == []
        )
