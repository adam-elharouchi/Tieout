import pytest
from hypothesis import given
from hypothesis import strategies as st

from tieout.ledger import accounts
from tieout.ledger.accounts import Account, Entry, Line

CENTS = st.integers(min_value=1, max_value=10**10)
ENTRIES = st.one_of(
    CENTS.map(lambda c: accounts.invoice_sent("INV1", "C1", c)),
    CENTS.map(lambda c: accounts.cash_landed(1, None, c)),
    st.dictionaries(st.tuples(st.just("C1"), st.text("123", min_size=1)), CENTS, min_size=1).map(
        lambda applied: accounts.match_approved(1, 1, "C1", applied, "why")
    ),
    CENTS.map(lambda c: accounts.credit_memo(1, 1, "C1", "INV1", c, "why")),
    CENTS.map(lambda c: accounts.cash_unapplied(1, 1, "C1", "INV1", c, "why")),
)


@given(ENTRIES)
def test_i1_every_entry_and_its_reversal_balance(entry: Entry) -> None:
    undone = accounts.reversal(entry, 9, "wrong")
    for e in (entry, undone):
        assert sum(x.debit_cents for x in e.lines) == sum(x.credit_cents for x in e.lines)

    net: dict[tuple[object, ...], int] = {}
    for x in entry.lines + undone.lines:
        key = (x.account, x.customer_id, x.invoice_id)
        net[key] = net.get(key, 0) + x.debit_cents - x.credit_cents
    assert set(net.values()) == {0}


def test_unbalanced_entry_is_refused() -> None:
    lines = (Line(Account.CASH, debit_cents=100), Line(Account.UNAPPLIED_CASH, credit_cents=99))
    with pytest.raises(ValueError, match="off by 1 cents"):
        Entry("cash", "why", lines)


@pytest.mark.parametrize("amounts", [(0, 0), (5, 5), (-5, 0), (1.5, 0), (True, 0)])
def test_line_needs_one_positive_amount_in_whole_cents(amounts: tuple[int, int]) -> None:
    with pytest.raises(ValueError, match="whole cents"):
        Line(Account.CASH, *amounts)


def test_a_reversal_cannot_be_reversed() -> None:
    undone = accounts.reversal(accounts.cash_landed(1, "C1", 100), 1, "wrong")
    with pytest.raises(ValueError, match="can't be reversed"):
        accounts.reversal(undone, 2, "again")
