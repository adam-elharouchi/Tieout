"""The rules in docs/matching.md, in order. Pure: no database, no network, and nothing posts here.

decide() says which rule fits and what it suggests. Only rule 1 sets posts, and the posting code
checks every balance again before it writes anything.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from tieout.money import dollars

INVOICE_NUMBER = re.compile(r"\bINV-\d{4}-\w+-\w+", re.IGNORECASE)


@dataclass(frozen=True)
class MissedTrip:
    """A billed trip that the log now says didn't run, and that hasn't been credited."""

    trip_id: str
    cents: int


@dataclass(frozen=True)
class InvoiceState:
    customer_id: str
    open_cents: int
    replaced_by: str | None = None
    missed: tuple[MissedTrip, ...] = ()


@dataclass(frozen=True)
class Payment:
    customer_id: str | None  # from the payer name; None if nobody has that name
    amount_cents: int
    note: str
    is_twin: bool = False


@dataclass(frozen=True)
class Applied:
    invoice_id: str
    cents: int
    credited: tuple[MissedTrip, ...] = ()

    @property
    def credit_cents(self) -> int:
        return sum(t.cents for t in self.credited)


@dataclass(frozen=True)
class Suggestion:
    lines: tuple[Applied, ...]
    reason: str


@dataclass(frozen=True)
class Decision:
    """Two or more suggestions means nothing is preselected. Rule 5 is the AI's turn."""

    rule: int
    suggestions: tuple[Suggestion, ...] = ()
    named: tuple[str, ...] = ()  # invoice numbers in the note, for the person to see
    posts: bool = False


def decide(payment: Payment, invoices: Mapping[str, InvoiceState]) -> Decision:
    numbers = tuple(dict.fromkeys(n.upper() for n in INVOICE_NUMBER.findall(payment.note)))
    named = tuple(n for n in numbers if n in invoices)

    if payment.customer_id is None:
        return Decision(6, named=named)
    if any(invoices[n].customer_id != payment.customer_id for n in named):
        return Decision(6, named=named)  # one customer's invoice, another customer's name

    mine = {
        i: x.open_cents
        for i, x in sorted(invoices.items())
        if x.customer_id == payment.customer_id and x.open_cents > 0
    }
    amount = payment.amount_cents
    same_amount = [i for i, cents in mine.items() if cents == amount]

    if len(numbers) == len(named) == 1:
        [number] = named
        if number in mine:
            exact = mine[number] == amount
            if exact and same_amount == [number] and not payment.is_twin:
                reason = f"The note names {number}, and the amount is exactly what it owes."
                suggestion = Suggestion((Applied(number, amount),), reason)
                return Decision(1, (suggestion,), named, posts=True)
            if exact:
                return Decision(2, _exact_but_unclear(payment, number, same_amount), named)
            suggestion = _short_or_over(amount, number, invoices[number], "")
            return Decision(2, (suggestion,), named)
        replacement = _replacement(number, invoices)
        if replacement in mine:
            why = f"{number} was cancelled and replaced by {replacement}. "
            suggestion = _short_or_over(amount, replacement, invoices[replacement], why)
            return Decision(2, (suggestion,), named)

    if len(same_amount) == 1:
        reason = f"{same_amount[0]} is the only open invoice for exactly this amount."
        return Decision(3, (Suggestion((Applied(same_amount[0], amount),), reason),), named)

    if sets := sets_that_fit(amount, mine, at_least=2):
        found = tuple(
            Suggestion(
                tuple(Applied(i, mine[i]) for i in fit),
                f"These {len(fit)} open invoices add up to exactly this amount.",
            )
            for fit in sets
        )
        return Decision(4, found, named)

    return Decision(5 if mine else 6, named=named)


def _exact_but_unclear(
    payment: Payment, number: str, same_amount: list[str]
) -> tuple[Suggestion, ...]:
    """Right number and amount, but it's a twin, or another open invoice is for the same amount."""
    amount = payment.amount_cents
    if payment.is_twin:
        reason = (
            f"The note names {number}, and the amount is exactly what it owes."
            " Another payment has the same customer, date and amount, so check that both are real."
        )
        return (Suggestion((Applied(number, amount),), reason),)
    return tuple(
        Suggestion(
            (Applied(i, amount),),
            f"The note names {i}, but another open invoice is for the same amount."
            if i == number
            else f"The amount is exactly what {i} owes, but the note names {number}.",
        )
        for i in sorted(same_amount, key=lambda i: i != number)
    )


def _short_or_over(amount: int, number: str, invoice: InvoiceState, why: str) -> Suggestion:
    """Only a short payment gets a credit, and only for missed trips in the log."""
    owed = invoice.open_cents
    # A credit as big as what's owed can't go with this payment. The log correction handles it.
    fits = sum(t.cents for t in invoice.missed) < owed
    credited = invoice.missed if amount < owed and fits else ()
    credit = sum(t.cents for t in credited)
    applied = min(amount, owed - credit)
    still_open, unapplied = owed - credit - applied, amount - applied

    parts = [f"{why}The payment is for {number}."]
    if amount < owed:
        parts.append(f"It's {dollars(owed - amount)} short.")
        if credit:
            trips = "1 billed trip" if len(credited) == 1 else f"{len(credited)} billed trips"
            parts.append(f"The trip log shows {trips} didn't run, so credit {dollars(credit)}.")
        elif not invoice.missed:
            parts.append("The trip log shows no missed trips to credit.")
    if still_open:
        parts.append(f"That leaves {dollars(still_open)} open.")
        if credit:
            parts.append("The trip log doesn't support the rest.")
        elif invoice.missed:
            parts.append("The trips that didn't run are credited separately.")
    if unapplied:
        parts.append(f"The extra {dollars(unapplied)} stays unapplied.")
    return Suggestion((Applied(number, applied, credited),), " ".join(parts))


def _replacement(number: str, invoices: Mapping[str, InvoiceState]) -> str | None:
    """The invoice that stands in for a cancelled one, even after several reissues."""
    current: str | None = invoices[number].replaced_by
    while current in invoices and (after := invoices[current].replaced_by):
        current = after
    return current


def sets_that_fit(amount: int, mine: Mapping[str, int], at_least: int) -> list[tuple[str, ...]]:
    """Every set of at least that many open invoices that adds up to exactly the amount."""
    open_ = list(mine.items())
    left = [0] * (len(open_) + 1)  # what the invoices from each position on add up to
    for n in range(len(open_) - 1, -1, -1):
        left[n] = left[n + 1] + open_[n][1]
    found: list[tuple[str, ...]] = []

    def search(start: int, needed: int, chosen: tuple[str, ...]) -> None:
        if needed == 0:
            if len(chosen) >= at_least:
                found.append(chosen)
            return
        for n in range(start, len(open_)):
            if left[n] < needed:
                return
            if open_[n][1] <= needed:
                search(n + 1, needed - open_[n][1], (*chosen, open_[n][0]))

    search(0, amount, ())
    return found
