"""Who owes what, and for how long (DESIGN.md §8.3). Pure: no database, no network."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

BUCKETS = ("0–30", "31–60", "61–90", "Over 90")
NEARING, OVER = "nearing 60 days", "over 60 days"


@dataclass(frozen=True)
class OpenInvoice:
    id: str
    customer_id: str
    customer: str
    invoice_date: date
    cents: int


@dataclass(frozen=True)
class Account:
    customer: str
    buckets: tuple[int, ...]
    oldest: int  # days

    @property
    def total(self) -> int:
        return sum(self.buckets)

    @property
    def flag(self) -> str:
        if self.oldest > 60:
            return OVER
        return NEARING if self.oldest >= 45 else ""


def bucket(days: int) -> int:
    """A place in BUCKETS."""
    return sum(days > last for last in (30, 60, 90))


def age(invoices: Iterable[OpenInvoice], today: date) -> list[Account]:
    """One row for each customer, oldest first. Each invoice counts from its own date."""
    by_customer: dict[str, list[OpenInvoice]] = defaultdict(list)
    for i in invoices:
        by_customer[i.customer_id].append(i)
    accounts = []
    for mine in by_customer.values():
        buckets = [0] * len(BUCKETS)
        for i in mine:
            buckets[bucket((today - i.invoice_date).days)] += i.cents
        oldest = max((today - i.invoice_date).days for i in mine)
        accounts.append(Account(mine[0].customer, tuple(buckets), oldest))
    return sorted(accounts, key=lambda a: (-a.oldest, -a.total, a.customer))
