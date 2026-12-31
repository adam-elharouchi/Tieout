"""One simulated month, three ways: nothing, basic matching and Tieout (DESIGN.md §8.4, §8.5).

compare() needs the answer key, so it only runs on Adam's computer, through
python -m tieout.run --seed 7 --baseline. The site reads the counts it saved.
"""

import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from tieout.billing import invoice_numbers
from tieout.matching.rules import INVOICE_NUMBER

if TYPE_CHECKING:  # the site never loads the generator
    from tieout.generator.month import Month
    from tieout.run import Billed

FOLDER = Path(__file__).parent / "baselines"
Bills = dict[str, dict[str, int]]  # invoice -> trip -> cents


@dataclass(frozen=True)
class Counts:
    payments: int
    posted: int  # without a person
    wrong: int
    invoices: int
    need_correction: int
    bad_trips_billed: int

    @property
    def exceptions(self) -> int:
        return self.payments - self.posted


@dataclass(frozen=True)
class Compared:
    trips: int
    complete_trips: int
    days_to_pay: int  # added up over every matched payment
    paid: int
    nothing: Counts
    basic: Counts
    tieout: Counts


def compare(month: "Month", billed: "Billed", first: date, posted: int, wrong: int) -> Compared:
    """posted and wrong are Tieout's own automatic postings, from eval."""
    status = {c.trip_id: c.status for c in month.corrections if c.status}
    copies = {t for t, s in status.items() if s == "not_real"}
    not_owed = copies | {t for t, s in status.items() if s == "missed"}
    bad = {c.trip.id for c in billed.checked if c.problems}

    def counts(bills: Bills, posted: int, wrong: int, extra: Bills | None = None) -> Counts:
        sent = bills | (extra or {})
        return Counts(
            payments=len(bank),
            posted=posted,
            wrong=wrong,
            invoices=len(sent),
            need_correction=sum(not not_owed.isdisjoint(trips) for trips in sent.values()),
            bad_trips_billed=sum(len(bad & trips.keys()) for trips in bills.values()),
        )

    def bills_of(invoices: list) -> Bills:
        return {i.id: {x.trip_id: x.amount_cents for x in i.lines} for i in invoices}

    regular = bills_of(billed.regular)
    unchecked = _bill_without_checks(month, first)
    bank = {b.bank_ref: b for b in (*month.bank_file, *month.bank_file_second_copy)}
    answers: dict[str, set[str]] = defaultdict(set)
    for m in month.matches:
        answers[m.bank_ref].add(m.invoice_id)

    # Basic matching: one exact invoice number, and exactly what that invoice owes.
    owed = {i.id: i.amount_cents for i in month.opening_invoices}
    owed |= {i: sum(trips.values()) for i, trips in unchecked.items()}
    basic_posted = basic_wrong = 0
    for b in sorted(bank.values(), key=lambda b: (b.paid_on, b.bank_ref)):
        # The bank file was made for Tieout's invoices. Here the customer pays the one they were
        # sent, minus any duplicate day.
        amount = b.amount_cents
        for i in answers[b.bank_ref] & unchecked.keys():
            amount += sum(cents for t, cents in unchecked[i].items() if t not in copies)
            amount -= sum(regular[i].values())
        numbers = {n.upper() for n in INVOICE_NUMBER.findall(b.note)}
        if len(numbers) == 1 and owed.get(number := numbers.pop()) == amount:
            owed[number] = 0
            basic_posted += 1
            basic_wrong += answers[b.bank_ref] != {number}

    sent = {i.id: i.invoice_date for i in (*month.opening_invoices, *billed.regular)}
    days = [
        (bank[ref].paid_on - max(sent[i] for i in invoices)).days
        for ref, invoices in answers.items()
    ]
    return Compared(
        trips=len(month.trips),
        complete_trips=len(month.trips) - len(bad),
        days_to_pay=sum(days),
        paid=len(days),
        nothing=counts(unchecked, 0, 0),
        basic=counts(unchecked, basic_posted, basic_wrong),
        tieout=counts(regular, posted, wrong, bills_of(billed.extra)),
    )


def _bill_without_checks(month: "Month", first: date) -> Bills:
    """Bill anything on a known route that the log says ran."""
    numbers = invoice_numbers(month.routes, first)
    rates = {r.id: r.daily_rate_cents for r in month.routes}
    bills: Bills = defaultdict(dict)
    for t in month.trips:
        if t.route_id in rates and t.status == "ran":
            bills[numbers[t.route_id]][t.id] = rates[t.route_id]
    return dict(bills)


def _file(copy_name: str) -> Path:
    """Every copy of the same month shares one file: "seed-7-2026-10 #3" is seed-7-2026-10."""
    return FOLDER / f"{Path(copy_name.split(' #')[0]).name}.json"


def save(copy_name: str, found: Compared) -> Path:
    FOLDER.mkdir(exist_ok=True)
    path = _file(copy_name)
    path.write_text(json.dumps(asdict(found), indent=2) + "\n")
    return path


def saved(copy_name: str) -> Compared | None:
    path = _file(copy_name)
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    return Compared(
        **data | {name: Counts(**data[name]) for name in ("nothing", "basic", "tieout")}
    )


def percent(part: int, whole: int, places: int = 0) -> str:
    return f"{100 * part / whole:.{places}f}%" if whole else "0%"


def report(copy_name: str, c: Compared) -> str:
    runs = (c.nothing, c.basic, c.tieout)
    rows = [
        ("Exceptions", [f"{r.exceptions} of {r.payments}" for r in runs]),
        ("Wrong automatic postings", [str(r.wrong) for r in runs]),
        ("Need a correction", [f"{r.need_correction} of {r.invoices}" for r in runs]),
        ("Bad trips billed", [str(r.bad_trips_billed) for r in runs]),
    ]
    out = [f"{copy_name}, simulated month", ""]
    out.append(f"{'':<26}{'NOTHING':>14}{'BASIC':>14}{'TIEOUT':>14}")
    out += [f"{name:<26}" + "".join(f"{v:>14}" for v in values) for name, values in rows]
    complete = percent(c.complete_trips, c.trips, 1)
    out += ["", f"Same in every run: {complete} of trips arrived complete, and customers paid"]
    return "\n".join([*out, f"{c.days_to_pay / c.paid:.1f} days after the invoice on average."])


def baseline(seed: int, month: date) -> None:
    """Run the month, check it against the answer key, and save the comparison."""
    from tieout.eval import evaluate
    from tieout.generator.month import generate
    from tieout.run import check_and_bill

    made = generate(seed, month)
    billed = check_and_bill(list(made.trips), list(made.routes), list(made.corrections), month)
    name, score = evaluate(seed, month)
    found = compare(made, billed, month, score.posted, len(score.wrong))
    path = save(name, found)
    print(report(name, found))
    print(f"\nSaved for the scorecard in {path}")
