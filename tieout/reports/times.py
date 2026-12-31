"""Time per item (DESIGN.md §9.4). Pure: no database, no network.

From first opening an item to its first decision, and to its last. Breaks are included.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

LABEL = "Simulated testers. A script's times say nothing about how fast a person works."


@dataclass(frozen=True)
class ItemTime:
    item_id: int
    opened: datetime | None
    first: datetime
    last: datetime
    unsettled: bool = False  # sent back, and still waiting

    @property
    def to_first(self) -> timedelta | None:
        return self.first - self.opened if self.opened and self.opened <= self.first else None

    @property
    def to_last(self) -> timedelta | None:
        if self.unsettled or self.opened is None or self.to_first is None:
            return None
        return self.last - self.opened


def middle(times: Iterable[timedelta | None]) -> timedelta | None:
    found = [t for t in times if t is not None]
    return median(found) if found else None


def report(name: str, items: Sequence[ItemTime]) -> str:
    def row(label: object, first: timedelta | None, last: timedelta | None) -> str:
        shown = ["-" if t is None else str(t) for t in (first, last)]
        return f"  {label!s:<8}{shown[0]:>18}{shown[1]:>18}"

    out = [f"TIME PER ITEM  {name}: {len(items)} decided", LABEL, ""]
    out.append(f"  {'Item':<8}{'First decision':>18}{'Last decision':>18}")
    out += [row(i.item_id, i.to_first, i.to_last) for i in items]
    out.append(row("Median", middle(i.to_first for i in items), middle(i.to_last for i in items)))
    skipped = sum(i.to_first is None for i in items)
    if skipped:
        out.append(f"{skipped} decided without being opened first, so not in either median.")
    waiting = sum(i.unsettled for i in items)
    if waiting:
        out.append(f"{waiting} sent back and still waiting, so not in the last-decision median.")
    return "\n".join(out)
