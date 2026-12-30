"""What each case debits and credits (DESIGN.md §5.2). Pure: no database, no network."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum


class Account(StrEnum):
    CASH = "cash"
    ACCOUNTS_RECEIVABLE = "accounts_receivable"
    UNAPPLIED_CASH = "unapplied_cash"
    ROUTE_REVENUE = "route_revenue"
    BILLING_CREDITS = "billing_credits"


@dataclass(frozen=True)
class Line:
    account: Account
    debit_cents: int = 0
    credit_cents: int = 0
    customer_id: str | None = None
    invoice_id: str | None = None

    def __post_init__(self) -> None:
        amounts = (self.debit_cents, self.credit_cents)
        if any(type(a) is not int for a in amounts) or min(amounts) != 0 or max(amounts) <= 0:
            raise ValueError(f"A line needs one positive amount in whole cents, not {amounts}.")


@dataclass(frozen=True)
class Entry:
    kind: str
    reason: str
    lines: tuple[Line, ...]
    invoice_id: str | None = None
    item_id: int | None = None
    round: int | None = None
    reverses_entry_id: int | None = None

    def __post_init__(self) -> None:
        off = sum(x.debit_cents - x.credit_cents for x in self.lines)
        if len(self.lines) < 2 or off:
            raise ValueError(f"Debits must equal credits. This entry is off by {off} cents.")


def _receivable(customer_id: str, invoice_id: str, debit: int = 0, credit: int = 0) -> Line:
    return Line(Account.ACCOUNTS_RECEIVABLE, debit, credit, customer_id, invoice_id)


def invoice_sent(invoice_id: str, customer_id: str, cents: int) -> Entry:
    lines = (
        _receivable(customer_id, invoice_id, debit=cents),
        Line(Account.ROUTE_REVENUE, credit_cents=cents, customer_id=customer_id),
    )
    return Entry("invoice", "Invoice sent", lines, invoice_id=invoice_id)


def cash_landed(item_id: int, customer_id: str | None, cents: int) -> Entry:
    lines = (
        Line(Account.CASH, debit_cents=cents, customer_id=customer_id),
        Line(Account.UNAPPLIED_CASH, credit_cents=cents, customer_id=customer_id),
    )
    return Entry("cash", "Payment landed", lines, item_id=item_id)


def match_approved(
    item_id: int,
    round_no: int,
    payer_id: str | None,
    applied: Mapping[tuple[str, str], int],
    reason: str,
) -> Entry:
    """applied maps (customer, invoice) to cents."""
    lines = (
        Line(Account.UNAPPLIED_CASH, debit_cents=sum(applied.values()), customer_id=payer_id),
        *(_receivable(c, i, credit=cents) for (c, i), cents in sorted(applied.items())),
    )
    return Entry("match", reason, lines, item_id=item_id, round=round_no)


def credit_memo(
    item_id: int, round_no: int, customer_id: str, invoice_id: str, cents: int, reason: str
) -> Entry:
    lines = (
        Line(Account.BILLING_CREDITS, debit_cents=cents, customer_id=customer_id),
        _receivable(customer_id, invoice_id, credit=cents),
    )
    return Entry("credit", reason, lines, invoice_id, item_id, round_no)


def cash_unapplied(
    item_id: int, round_no: int, customer_id: str, invoice_id: str, cents: int, reason: str
) -> Entry:
    """Before crediting a paid invoice: hand the cash back to the customer's unapplied balance."""
    lines = (
        _receivable(customer_id, invoice_id, debit=cents),
        Line(Account.UNAPPLIED_CASH, credit_cents=cents, customer_id=customer_id),
    )
    return Entry("unapply", reason, lines, invoice_id, item_id, round_no)


def reversal(original: Entry, entry_id: int, reason: str, round_no: int | None = None) -> Entry:
    """The same lines with debits and credits swapped."""
    if original.kind == "reversal":
        raise ValueError("A reversal can't be reversed. Post the right entry instead.")
    swapped = tuple(
        replace(x, debit_cents=x.credit_cents, credit_cents=x.debit_cents) for x in original.lines
    )
    return Entry(
        "reversal", reason, swapped, original.invoice_id, original.item_id, round_no, entry_id
    )
