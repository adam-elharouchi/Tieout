"""One test for each rule in docs/matching.md, then whole months against the answer key."""

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tieout.generator.month import Month, generate
from tieout.matching.rules import (
    Applied,
    Decision,
    InvoiceState,
    MissedTrip,
    Payment,
    decide,
)
from tieout.run import check_and_bill

A, B, C = "INV-2610-C1-1", "INV-2610-C1-2", "INV-2610-C1-3"
SEPTEMBER, OTHER = "INV-2609-C1-1", "INV-2610-C2-1"
BOOKS = {
    A: InvoiceState("C1", 47_520),
    B: InvoiceState("C1", 30_000),
    C: InvoiceState("C1", 12_345),
    OTHER: InvoiceState("C2", 47_520),
}
PAID = Payment("C1", 47_520, f"Invoice {A}")


def lines(decision: Decision) -> list[tuple[Applied, ...]]:
    return [s.lines for s in decision.suggestions]


# Rule 1


@pytest.mark.parametrize("note", [A, f"Invoice {A}.", f"for {A.lower()}, thanks", f"{A} {A}"])
def test_rule_1_posts_an_exact_match(note: str) -> None:
    found = decide(replace(PAID, note=note), BOOKS)
    assert (found.rule, found.posts, lines(found)) == (1, True, [(Applied(A, 47_520),)])


@pytest.mark.parametrize(
    ("change", "books"),
    [
        ({"note": ""}, {}),
        ({"note": f"{A} and {B}"}, {}),
        ({"note": f"{A} or INV-2608-C1-1"}, {}),  # a number nobody knows
        ({"amount_cents": 47_519}, {}),
        ({"amount_cents": 47_521}, {}),
        ({"customer_id": None}, {}),
        ({"customer_id": "C2"}, {}),
        ({"is_twin": True}, {}),
        ({}, {SEPTEMBER: InvoiceState("C1", 47_520)}),
        ({}, {A: InvoiceState("C1", 0)}),
    ],
)
def test_rule_1_needs_every_condition(
    change: dict[str, object], books: dict[str, InvoiceState]
) -> None:
    assert not decide(replace(PAID, **change), BOOKS | books).posts


# Rule 2


def test_rule_2_short_with_missed_days_suggests_a_credit() -> None:
    missed = tuple(MissedTrip(f"T{n}", 40_000) for n in range(3))
    books = {A: InvoiceState("C1", 8_800_000, missed=missed)}
    found = decide(Payment("C1", 8_520_000, f"{A}. Route 7 missed 5 days"), books)
    assert (found.rule, found.posts) == (2, False)
    assert lines(found) == [(Applied(A, 8_520_000, missed),)]
    assert found.suggestions[0].lines[0].credit_cents == 120_000
    assert "credit 1,200.00. That leaves 1,600.00 open." in found.suggestions[0].reason


def test_rule_2_short_with_a_clean_log_suggests_no_credit() -> None:
    found = decide(replace(PAID, amount_cents=40_000), BOOKS)
    assert (found.rule, lines(found)) == (2, [(Applied(A, 40_000),)])
    assert "no missed trips" in found.suggestions[0].reason


def test_rule_2_credit_bigger_than_the_gap_leaves_cash_unapplied() -> None:
    missed = (MissedTrip("T1", 10_000),)
    books = {A: InvoiceState("C1", 47_520, missed=missed)}
    found = decide(replace(PAID, amount_cents=40_000), books)
    assert lines(found) == [(Applied(A, 37_520, missed),)]
    assert "extra 24.80 stays unapplied" in found.suggestions[0].reason


def test_rule_2_over_applies_only_what_is_owed() -> None:
    found = decide(replace(PAID, amount_cents=50_000), BOOKS)
    assert (found.rule, lines(found)) == (2, [(Applied(A, 47_520),)])
    assert "extra 24.80 stays unapplied" in found.suggestions[0].reason


def test_rule_2_cancelled_invoice_suggests_its_latest_replacement() -> None:
    books = {
        A: InvoiceState("C1", 0, replaced_by=B),
        B: InvoiceState("C1", 0, replaced_by=C),
        C: InvoiceState("C1", 1_369_500),
    }
    found = decide(replace(PAID, amount_cents=1_577_000), books)
    assert (found.rule, found.posts, lines(found)) == (2, False, [(Applied(C, 1_369_500),)])
    assert "extra 2,075.00 stays unapplied" in found.suggestions[0].reason


def test_rule_2_same_amount_twice_shows_both_with_the_named_one_marked() -> None:
    books = BOOKS | {SEPTEMBER: InvoiceState("C1", 47_520)}
    found = decide(replace(PAID, note=f"Invoice {SEPTEMBER}"), books)
    assert found.rule == 2
    assert lines(found) == [(Applied(SEPTEMBER, 47_520),), (Applied(A, 47_520),)]
    assert found.suggestions[0].reason.startswith(f"The note names {SEPTEMBER}")


def test_rule_2_clear_twin_suggests_the_named_invoice() -> None:
    books = BOOKS | {B: InvoiceState("C1", 47_520)}
    found = decide(replace(PAID, note=B, is_twin=True), books)
    assert (found.rule, found.posts, lines(found)) == (2, False, [(Applied(B, 47_520),)])
    assert "Another payment" in found.suggestions[0].reason


# Rules 3 to 6


@pytest.mark.parametrize("note", ["", "INV-2608-C1-1", "October buses"])
def test_rule_3_one_invoice_for_the_exact_amount(note: str) -> None:
    found = decide(replace(PAID, note=note), BOOKS)
    assert (found.rule, found.posts, lines(found)) == (3, False, [(Applied(A, 47_520),)])


def test_rule_4_one_set_that_adds_up() -> None:
    found = decide(Payment("C1", 77_520, ""), BOOKS)
    assert (found.rule, found.posts) == (4, False)
    assert lines(found) == [(Applied(A, 47_520), Applied(B, 30_000))]


def test_rule_4_shows_every_set_that_fits() -> None:
    owed = {A: 100, B: 200, C: 300, SEPTEMBER: 400}
    books = {i: InvoiceState("C1", cents) for i, cents in owed.items()}
    found = decide(Payment("C1", 500, ""), books)
    assert (found.rule, len(found.suggestions)) == (4, 2)


def test_rule_5_is_the_ais_turn() -> None:
    assert decide(Payment("C1", 99, "half of Mill"), BOOKS) == Decision(5)


def test_rule_5_also_gets_two_invoices_for_the_same_amount_with_no_note() -> None:
    books = BOOKS | {SEPTEMBER: InvoiceState("C1", 47_520)}
    assert decide(replace(PAID, note=""), books) == Decision(5)


@pytest.mark.parametrize(
    ("payment", "named"),
    [
        (Payment(None, 47_520, A), (A,)),
        (Payment("C2", 47_520, A), (A,)),  # C1's invoice, C2's name
        (Payment("C2", 47_520, f"{OTHER} {A}"), (OTHER, A)),
        (Payment("C9", 47_520, ""), ()),  # owes nothing
    ],
)
def test_rule_6_goes_to_a_person_with_no_suggestion(
    payment: Payment, named: tuple[str, ...]
) -> None:
    assert decide(payment, BOOKS) == Decision(6, named=named)


@given(
    owed=st.lists(st.integers(1, 60), min_size=1, max_size=8),
    amount=st.integers(1, 200),
    named=st.none() | st.integers(0, 7),
    missed=st.integers(0, 40),
    twin=st.booleans(),
)
def test_no_suggestion_ever_uses_more_than_there_is(
    owed: list[int], amount: int, named: int | None, missed: int, twin: bool
) -> None:
    trips = (MissedTrip("T1", missed),) if missed else ()
    books = {f"INV-2610-C1-{n}": InvoiceState("C1", o, None, trips) for n, o in enumerate(owed)}
    note = "" if named is None else f"INV-2610-C1-{named}"
    for s in decide(Payment("C1", amount, note, twin), books).suggestions:
        assert 0 < sum(x.cents for x in s.lines) <= amount
        for x in s.lines:
            assert x.cents > 0
            assert x.cents + x.credit_cents <= books[x.invoice_id].open_cents


# Whole months. Rule 1 goes first for every payment, then the leftovers get suggestions.

OCTOBER = date(2026, 10, 1)
EXPECTED = {
    "short_payment": 2, "overpayment": 2, "wrong_month": 2, "twin_payment": 2, "no_note": 3,
    "many_invoices": 4, "vague_note": 5, "unknown_payer": 6, "wrong_payer_name": 6,
}  # fmt: skip


def play(month: Month) -> dict[str, Decision]:
    billed = check_and_bill(list(month.trips), list(month.routes), list(month.corrections), OCTOBER)
    late = {c.trip_id for c in billed.late_fixes}
    books = {i.id: InvoiceState(i.customer_id, i.amount_cents) for i in month.opening_invoices}
    for i in billed.regular:
        missed = tuple(MissedTrip(x.trip_id, x.amount_cents) for x in i.lines if x.trip_id in late)
        books[i.id] = InvoiceState(i.customer_id, i.amount_cents, None, missed)
    payers = {n: c.id for c in month.customers for n in (c.name, c.bank_name)}
    bank = month.bank_file_second_copy
    seen = Counter((payers.get(b.payer_name), b.paid_on, b.amount_cents) for b in bank)

    done, waiting = {}, {}
    for b in bank:
        payer = payers.get(b.payer_name)
        twin = seen[payer, b.paid_on, b.amount_cents] > 1
        payment = Payment(payer, b.amount_cents, b.note, twin)
        found = decide(payment, books)
        if found.posts:
            done[b.bank_ref] = found
            [x] = found.suggestions[0].lines
            books[x.invoice_id] = replace(books[x.invoice_id], open_cents=0)
        else:
            waiting[b.bank_ref] = payment
    return done | {ref: decide(payment, books) for ref, payment in waiting.items()}


@pytest.mark.parametrize("seed", [7, 11, 23])
def test_whole_month_against_the_answer_key(seed: int) -> None:
    month = generate(seed, OCTOBER)
    right: dict[str, dict[str, int]] = defaultdict(dict)
    for m in month.matches:
        right[m.bank_ref][m.invoice_id] = m.amount_cents
    found = play(month)

    posted = {ref: d for ref, d in found.items() if d.posts}
    assert len(posted) >= 70
    for ref, d in posted.items():
        assert {x.invoice_id: x.cents for x in d.suggestions[0].lines} == right[ref]

    for e in month.planted_errors:
        if e.kind not in EXPECTED:
            continue
        d = found[e.subject_id]
        assert (d.rule, d.posts) == (EXPECTED[e.kind], False), e
        if d.suggestions:
            offered = [{x.invoice_id: x.cents for x in s.lines} for s in d.suggestions]
            assert right[e.subject_id] in offered, e
            assert len(offered) == (2 if e.kind == "wrong_month" else 1), e


@pytest.mark.parametrize(
    ("missed", "paid", "ends"),
    [
        # Some of the gap is a credit, and the log doesn't explain the rest.
        ((20,), 50, "That leaves 0.30 open. The trip log doesn't support the rest."),
        # The credit covers the whole gap, so nothing is left to explain.
        ((50,), 50, "so credit 0.50."),
        # No credit at all.
        ((), 50, "The trip log shows no missed trips to credit. That leaves 0.50 open."),
        # The credit is as big as what's owed, so it has its own place in the queue.
        ((100,), 50, "That leaves 0.50 open. The trips that didn't run are credited separately."),
    ],
)
def test_short_payment_says_why_the_rest_stays_open(
    missed: tuple[int, ...], paid: int, ends: str
) -> None:
    number = "INV-2610-C01-1"
    trips = tuple(MissedTrip(f"T{n}", cents) for n, cents in enumerate(missed))
    books = {number: InvoiceState("C01", 100, None, trips)}
    [s] = decide(Payment("C01", paid, number, is_twin=False), books).suggestions
    assert s.reason.endswith(ends)
