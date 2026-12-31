"""Read what a person typed or ticked on the item page. Pure: no database, no network."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from tieout.matching.rules import Applied, MissedTrip
from tieout.money import dollars

AMOUNT = re.compile(r"\$?(\d{1,3}(?:,\d{3})+|\d{1,10})(?:\.(\d{2}))?", re.ASCII)


class NotReady(ValueError):
    """The form can't be posted as it is. The message is shown to the person."""


@dataclass(frozen=True)
class Choosable:
    """An invoice the person may apply this payment to, and the trips they may credit on it."""

    invoice_id: str
    owes: int
    trips: tuple[MissedTrip, ...] = ()


def cents(text: str) -> int:
    """'85,200.00' is 8520000. No floats, so nothing is ever rounded."""
    found = AMOUNT.fullmatch(text.strip())
    if not found:
        raise NotReady(f"'{text.strip()[:20]}' isn't an amount. Type it like 85,200.00.")
    return int(found[1].replace(",", "")) * 100 + int(found[2] or 0)


def edited(
    payment_cents: int,
    choices: Mapping[str, Choosable],
    amounts: Mapping[str, str],
    ticked: Sequence[str],
) -> list[Applied]:
    """Turn the Edit form into lines to post, or say what's wrong with it."""
    if any(i not in choices for i, text in amounts.items() if text.strip()):
        raise NotReady("One of these invoices can't be chosen any more. Open the item again.")
    wanted = set(ticked)
    if wanted - {t.trip_id for c in choices.values() for t in c.trips}:
        raise NotReady("One of these trips can't be credited any more. Open the item again.")
    lines = []
    for number, choice in choices.items():
        applied = cents(amounts[number]) if amounts.get(number, "").strip() else 0
        trips = tuple(t for t in choice.trips if t.trip_id in wanted)
        if trips and not applied:
            raise NotReady(f"Type an amount for {number}, or untick its trips.")
        if not applied:
            continue
        line = Applied(number, applied, trips)
        if applied + line.credit_cents > choice.owes:
            credit = f" with a {dollars(line.credit_cents)} credit" if trips else ""
            raise NotReady(
                f"{number} owes {dollars(choice.owes)}, so {dollars(applied)}{credit} is too much."
            )
        lines.append(line)
    if not lines:
        raise NotReady("Type an amount for at least one invoice.")
    if sum(1 for x in lines if x.credited) > 1:
        raise NotReady("One decision can credit one invoice. Untick the trips on the others.")
    total = sum(x.cents for x in lines)
    if total > payment_cents:
        raise NotReady(
            f"These add up to {dollars(total)}, but the payment is {dollars(payment_cents)}."
        )
    return lines
