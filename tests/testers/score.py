"""What each simulated tester got wrong, at first and at the end (DESIGN.md §9.9). Pure."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from tieout.reports.times import LABEL

Lines = Mapping[str, int]  # invoice -> cents


@dataclass(frozen=True)
class Done:
    """One item. first is what the first decision posted: nothing, if it was a rejection."""

    item_id: int
    answer: Lines
    first: Lines | None  # None: never decided
    final: Lines
    postings: int = 0

    @property
    def wrong_first(self) -> bool:
        return self.first is not None and self.first != self.answer

    @property
    def wrong_last(self) -> bool:
        return self.first is not None and self.final != self.answer


@dataclass(frozen=True)
class Result:
    tester: str
    copy: str
    finished: bool
    items: Sequence[Done]
    to_first: timedelta | None
    to_last: timedelta | None
    stuck: Sequence[str] = field(default_factory=tuple)
    problems: Sequence[str] = field(default_factory=tuple)

    @property
    def decided(self) -> int:
        return sum(i.first is not None for i in self.items)


def report(title: str, results: Sequence[Result], notes: Sequence[str]) -> str:
    """Broken runs are listed, but their numbers aren't (§9.5)."""

    def rate(wrong: int, of: int) -> str:
        return f"{wrong} of {of}" if of else "-"

    out = [f"SIMULATED TESTERS  {title}", LABEL, ""]
    out.append(
        f"{'':<4}{'DECIDED':>8}{'LEFT':>6}{'WRONG AT FIRST':>16}{'WRONG AT END':>14}"
        f"{'MEDIAN TO FIRST':>18}{'MEDIAN TO LAST':>18}{'STUCK':>7}"
    )
    for r in results:
        if not r.finished:
            out.append(f"{r.tester:<4}  broken run, not counted ({r.copy})")
            continue
        first = rate(sum(i.wrong_first for i in r.items), r.decided)
        last = rate(sum(i.wrong_last for i in r.items), r.decided)
        out.append(
            f"{r.tester:<4}{r.decided:>8}{len(r.items) - r.decided:>6}{first:>16}{last:>14}"
            f"{r.to_first or '-'!s:>18}{r.to_last or '-'!s:>18}{len(r.stuck):>7}"
        )
    out.append("")
    for r in results:
        for about, places in (
            ("wrong at first", [n for n, i in enumerate(r.items, 1) if i.wrong_first]),
            ("still wrong at the end", [n for n, i in enumerate(r.items, 1) if i.wrong_last]),
            ("posted more than once", [n for n, i in enumerate(r.items, 1) if i.postings > 1]),
        ):
            if r.finished and places:
                out.append(f"{r.tester} {about}: exception {', '.join(map(str, places))}")
        out += [f"{r.tester} stuck: {s}" for s in r.stuck]
        out += [f"{r.tester} books: {p}" for p in r.problems]
    tie = not any(r.problems for r in results)
    out.append(f"Books: {'every copy TIES' if tie else 'NOT every copy ties'}")
    return "\n".join([*out, "", *notes])
