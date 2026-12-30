"""Build one month in memory. The same seed and month always give the same result."""

import calendar
import random
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from itertools import combinations

from tieout.billing import invoice_id
from tieout.generator import names
from tieout.records import Correction, Route, Trip

GOLDEN = "golden"
# How many payments of each kind (DESIGN.md §2). The other 75 are clean.
SINGLE_CASES = {
    "short_payment": 3,  # the golden case is the fourth
    "overpayment": 3,
    "no_note": 4,
    "unknown_payer": 1,
    "wrong_payer_name": 3,
    "wrong_month": 2,
    "clean": 75,
    "unpaid": 3,  # no payment: these get cancelled and reissued
}
GROUP_CASES = (
    ("many_invoices", 3), ("many_invoices", 3), ("many_invoices", 2), ("many_invoices", 2),
    ("twin_payment", 2), ("vague_note", 2), ("vague_note", 2),
)  # fmt: skip
BAD_TRIPS = {
    "missing_field": 40,
    "duplicate_trip": 24,
    "unknown_route": 12,
    "date_outside_month": 12,
}
SPARE_SEPTEMBER = 2  # unpaid older invoices that nobody confuses with October
UNTOUCHED = {GOLDEN, "twin_payment", "wrong_month"}  # exact amounts: no bad or missed trips


@dataclass(frozen=True)
class Customer:
    id: str
    name: str
    company: str
    bank_name: str


@dataclass(frozen=True)
class OpeningInvoice:
    id: str
    customer_id: str
    invoice_date: date
    amount_cents: int


@dataclass(frozen=True)
class BankLine:
    bank_ref: str
    payer_name: str
    paid_on: date
    amount_cents: int
    note: str


@dataclass(frozen=True)
class Match:
    bank_ref: str
    invoice_id: str
    amount_cents: int


@dataclass(frozen=True)
class PlantedError:
    kind: str
    subject_id: str


@dataclass(frozen=True)
class Month:
    customers: tuple[Customer, ...]
    routes: tuple[Route, ...]
    trips: tuple[Trip, ...]
    corrections: tuple[Correction, ...]
    opening_invoices: tuple[OpeningInvoice, ...]
    bank_file: tuple[BankLine, ...]
    bank_file_second_copy: tuple[BankLine, ...]
    matches: tuple[Match, ...]
    planted_errors: tuple[PlantedError, ...]


@dataclass
class _School:
    """One customer's school, which becomes one invoice."""

    customer: Customer
    name: str
    number: int
    case: str
    routes: list[Route] = field(default_factory=list)
    billed: list[Trip] = field(default_factory=list)
    amount: int = 0
    invoice: str = ""


class _Ambiguous(Exception):
    """Two amounts collided by chance, so a planted case would have two right answers."""


def generate(seed: int, month: date) -> Month:
    first = month.replace(day=1)
    if len(_weekdays(first)) < 22:
        raise ValueError(f"{first:%Y-%m} has fewer than 22 weekdays. The golden case needs 22.")
    rng = random.Random(seed)
    for _ in range(500):
        try:
            return _Builder(rng, first).build()
        except _Ambiguous:
            continue
    raise RuntimeError(f"No unambiguous month found for seed {seed}.")


def _weekdays(first: date) -> list[date]:
    last = calendar.monthrange(first.year, first.month)[1]
    days = (first.replace(day=d) for d in range(1, last + 1))
    return [d for d in days if d.weekday() < 5]


def _sums(amounts: Iterable[int]) -> Counter[int]:
    """How many different sets of invoices add up to each total."""
    values = list(amounts)
    return Counter(sum(c) for n in range(1, len(values) + 1) for c in combinations(values, n))


class _Builder:
    def __init__(self, rng: random.Random, first: date) -> None:
        self.rng = rng
        self.first = first
        self.days = _weekdays(first)[:22]
        self.sent = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        self.trips: list[Trip] = []
        self.corrections: list[Correction] = []
        self.opening: list[OpeningInvoice] = []
        self.bank: list[BankLine] = []
        self.matches: list[Match] = []
        self.errors: list[PlantedError] = []
        self.refs = iter(rng.sample(range(100_000_000, 999_999_999), 200))

    def build(self) -> Month:
        self.customers = self._customers()
        self.schools = self._schools()
        self._routes()
        self._trips()
        self._september()
        self._check_amounts()
        for school in self.schools:
            self._pay(school)
        self._pay_groups()
        self._late_corrections()
        first_copy, second_copy = self._bank_files()
        return Month(
            customers=tuple(self.customers),
            routes=tuple(r for s in self.schools for r in s.routes),
            trips=tuple(self.trips),
            corrections=tuple(sorted(self.corrections, key=lambda c: (c.corrected_on, c.trip_id))),
            opening_invoices=tuple(sorted(self.opening, key=lambda i: i.id)),
            bank_file=first_copy,
            bank_file_second_copy=second_copy,
            matches=tuple(sorted(self.matches, key=lambda m: (m.bank_ref, m.invoice_id))),
            planted_errors=tuple(sorted(self.errors, key=lambda e: (e.kind, e.subject_id))),
        )

    # Who and what

    def _customers(self) -> list[Customer]:
        found = []
        for n, place in enumerate(self.rng.sample(names.PLACES, 35), start=1):
            kind, short = self.rng.choice(names.KINDS)
            company = names.COMPANIES[n % 3]
            found.append(
                Customer(f"C{n:02}", f"{place} {kind}", company, f"{place.upper()} {short}")
            )
        return found

    def _schools(self) -> list[_School]:
        """C01 is the golden case. The other 34 customers have 3 or 4 schools, 110 in all."""
        golden, *others = self.customers
        sizes = {c.id: 3 for c in others}
        for c in self.rng.sample(others, 8):
            sizes[c.id] = 4
        cases: dict[str, list[str]] = {c.id: [] for c in others}
        for (case, size), c in zip(GROUP_CASES, self.rng.sample(others, 7), strict=True):
            cases[c.id] += [case] * size
        singles = [case for case, n in SINGLE_CASES.items() for _ in range(n)]
        self.rng.shuffle(singles)
        for c in others:
            while len(cases[c.id]) < sizes[c.id]:
                cases[c.id].append(singles.pop())
        found = [_School(golden, "Main Campus", 1, GOLDEN)]
        for c in others:
            if cases[c.id].count("wrong_month") > 1:
                raise _Ambiguous
            chosen = sorted(self.rng.sample(names.SCHOOLS, sizes[c.id]))
            found += [
                _School(c, name, n, case)
                for n, (name, case) in enumerate(zip(chosen, cases[c.id], strict=True), start=1)
            ]
        for s in found:
            s.invoice = invoice_id(self.first, s.customer.id, s.number)
        return found

    def _routes(self) -> None:
        number = 0
        twin_rates: list[int] = []
        for s in self.schools:
            rates = [self.rng.randrange(28_000, 56_001, 500) for _ in range(self.rng.randint(1, 6))]
            if s.case == GOLDEN:
                rates = [40_000] * 10
            if s.case == "twin_payment":
                twin_rates = twin_rates or rates
                rates = twin_rates
            for rate in rates:
                number += 1
                s.routes.append(Route(f"R{number:03}", s.customer.id, s.name, rate))

    # The trip log

    def _trips(self) -> None:
        log = []
        for day in self.days:
            for s in self.schools:
                for route in s.routes:
                    missed = s.case not in UNTOUCHED and self.rng.random() < 0.004
                    status = "missed" if missed else "ran"
                    log.append((s, route, Trip("", route.id, "", day, status)))
        good = [
            i for i, (s, _, t) in enumerate(log) if t.status == "ran" and s.case not in UNTOUCHED
        ]
        chosen = self.rng.sample(good, sum(BAD_TRIPS.values()))
        kinds = [kind for kind, n in BAD_TRIPS.items() for _ in range(n)]
        bad = dict(zip(chosen, kinds, strict=True))
        fixed_on = self.sent + timedelta(days=24)
        number = 0
        for i, (s, route, trip) in enumerate(log):
            number += 1
            bus = f"BUS-{int(route.id[1:]) % 97 + 1:03}"
            trip = replace(trip, id=f"T{number:05}", bus_id=bus)
            kind = bad.get(i)
            if kind is None or kind == "duplicate_trip":
                self.trips.append(trip)
                if trip.status == "ran":
                    s.billed.append(trip)
                    s.amount += route.daily_rate_cents
                if kind is None:
                    continue
                number += 1
                copy = replace(trip, id=f"T{number:05}")
                self.trips.append(copy)
                self._correct(copy.id, fixed_on, "Copy of another trip", status="not_real")
                self.errors.append(PlantedError(kind, copy.id))
                continue
            wrong, fix, reason = self._spoil(trip, kind)
            self.trips.append(wrong)
            self._correct(trip.id, fixed_on, reason, **fix)
            self.errors.append(PlantedError(kind, trip.id))

    def _spoil(self, trip: Trip, kind: str) -> tuple[Trip, dict[str, object], str]:
        """The trip as it wrongly arrived, the values that fix it, and why."""
        if kind == "missing_field":
            name = self.rng.choice(("route_id", "bus_id", "service_date", "status"))
            label = name.removesuffix("_id").replace("_", " ")
            return replace(trip, **{name: None}), {name: getattr(trip, name)}, f"Added the {label}"
        if kind == "unknown_route":
            wrong = f"R{self.rng.randint(900, 999)}"
            return replace(trip, route_id=wrong), {"route_id": trip.route_id}, "Wrong route number"
        assert trip.service_date is not None
        moved = trip.service_date + timedelta(days=self.rng.choice((-31, 31)))
        return replace(trip, service_date=moved), {"service_date": trip.service_date}, "Wrong month"

    def _correct(self, trip_id: str, on: date, reason: str, **values: object) -> None:
        blank = Correction(trip_id, None, None, None, None, reason, "ops-1", on)
        self.corrections.append(replace(blank, **values))

    # Invoices that were already open

    def _september(self) -> None:
        before = self.first - timedelta(days=1)
        for s in self.schools:
            if s.case == "wrong_month":
                self._open_invoice(s, before, s.amount)
        spare = [s for s in self.schools if s.case == "clean"]
        for s in self.rng.sample(spare, SPARE_SEPTEMBER):
            self._open_invoice(s, before, s.amount + self.rng.randrange(20_000, 90_000, 500))

    def _open_invoice(self, s: _School, sent: date, amount: int) -> None:
        number = invoice_id(sent, s.customer.id, s.number)
        self.opening.append(OpeningInvoice(number, s.customer.id, sent, amount))

    def _check_amounts(self) -> None:
        """Every planted case must have exactly one right answer, whatever order things post in."""
        by_customer: dict[str, list[int]] = defaultdict(list)
        for s in self.schools:
            by_customer[s.customer.id].append(s.amount)
        for i in self.opening:
            by_customer[i.customer_id].append(i.amount_cents)
        for c in self.customers:
            mine = [s for s in self.schools if s.customer.id == c.id]
            amounts = Counter(by_customer[c.id])
            sums = _sums(by_customer[c.id])
            for s in mine:
                if amounts[s.amount] > 1 and s.case not in UNTOUCHED:
                    raise _Ambiguous
                if s.case == "no_note" and sums[s.amount] > 1:
                    raise _Ambiguous
            group = [s for s in mine if s.case == "many_invoices"]
            if group and sums[sum(s.amount for s in group)] > 1:
                raise _Ambiguous
            vague = [s for s in mine if s.case == "vague_note"]
            if vague and sums[vague[0].amount + vague[1].amount // 2] > 0:
                raise _Ambiguous

    # Payments

    def _paid_on(self) -> date:
        return self.sent + timedelta(days=self.rng.randint(4, 18))

    def _add_payment(
        self, payer: str, on: date, amount: int, note: str, paid: list[tuple[_School, int]]
    ) -> str:
        ref = f"BK{next(self.refs)}"
        self.bank.append(BankLine(ref, payer, on, amount, note))
        self.matches += [Match(ref, s.invoice, cents) for s, cents in paid]
        return ref

    def _pay(self, s: _School) -> None:
        payer = self.rng.choice((s.customer.name, s.customer.bank_name))
        amount = paid = s.amount
        note = self.rng.choice(("{}", "Invoice {}", "Payment for {}")).format(s.invoice)
        match s.case:
            case "unpaid" | "many_invoices" | "twin_payment" | "vague_note":
                return
            case "golden":
                amount = paid = s.amount - 280_000
                claim = "Route 7 missed 5 days ($2,000) and late fees ($800)"
                note = f"{s.invoice}. {claim}"
            case "short_payment":
                return self._pay_short(s, payer)
            case "overpayment":
                amount += self.rng.randrange(5_000, 250_000, 500)
            case "no_note":
                note = ""
            case "unknown_payer":
                payer, note = "", ""
            case "wrong_payer_name":
                payer = self._wrong_name(s.customer)
            case "wrong_month":
                september = invoice_id(self.first - timedelta(days=1), s.customer.id, s.number)
                note = f"Invoice {september}"
        ref = self._add_payment(payer, self._paid_on(), amount, note, [(s, paid)])
        if s.case != "clean":
            kind = "short_payment" if s.case == GOLDEN else s.case
            self.errors.append(PlantedError(kind, ref))

    def _pay_short(self, s: _School, payer: str) -> None:
        route = self.rng.choice(s.routes)
        claimed, fee = self.rng.randint(2, 5), self.rng.randrange(10_000, 90_000, 2_500)
        amount = s.amount - claimed * route.daily_rate_cents - fee
        note = f"{s.invoice}. Route {int(route.id[1:])} missed {claimed} days, and late fee"
        ref = self._add_payment(payer, self._paid_on(), amount, note, [(s, amount)])
        self.errors.append(PlantedError("short_payment", ref))

    def _wrong_name(self, customer: Customer) -> str:
        done = sum(e.kind == "wrong_payer_name" for e in self.errors)
        if done == 0:  # a typo
            at = self.rng.randint(1, 5)
            return customer.name[:at] + customer.name[at + 1 :]
        if done == 1:  # another customer's name
            return self.rng.choice([c.name for c in self.customers if c != customer])
        return self.rng.choice(names.STRANGERS)

    def _pay_groups(self) -> None:
        for c in self.customers:
            mine = [s for s in self.schools if s.customer == c]
            if many := [s for s in mine if s.case == "many_invoices"]:
                paid = [(s, s.amount) for s in many]
                total = sum(s.amount for s in many)
                ref = self._add_payment(c.name, self._paid_on(), total, "", paid)
                self.errors.append(PlantedError("many_invoices", ref))
            if vague := [s for s in mine if s.case == "vague_note"]:
                whole, part = vague
                half = part.amount // 2
                note = f"For {whole.name}, and half of {part.name}"
                paid = [(whole, whole.amount), (part, half)]
                ref = self._add_payment(c.name, self._paid_on(), whole.amount + half, note, paid)
                self.errors.append(PlantedError("vague_note", ref))
            if twins := [s for s in mine if s.case == "twin_payment"]:
                on = self._paid_on()
                for s in twins:
                    note = f"Invoice {s.invoice}"
                    ref = self._add_payment(c.name, on, s.amount, note, [(s, s.amount)])
                    self.errors.append(PlantedError("twin_payment", ref))

    # Corrections after the invoice went out

    def _late_corrections(self) -> None:
        """3 on unpaid invoices, 3 after a short payment arrived (the golden case and 2 more)."""
        paid_on = {m.invoice_id: b.paid_on for b in self.bank for m in self.matches
                   if m.bank_ref == b.bank_ref}  # fmt: skip
        short = [s for s in self.schools if s.case == "short_payment"][:2]
        for s in self.schools:
            if s.case == GOLDEN:
                claimed = [t for t in s.billed if t.route_id == "R007"][:5]
                missed = claimed[:3]
            elif s.case == "unpaid" or s in short:
                # The same route the customer complained about, if there was a complaint.
                route = self._route_in_note(s) or self.rng.choice(s.routes).id
                trips = [t for t in s.billed if t.route_id == route]
                missed = self.rng.sample(trips, self.rng.randint(1, 2))
            else:
                continue
            arrived = paid_on.get(s.invoice, self.sent + timedelta(days=5))
            for trip in missed:
                on = arrived + timedelta(days=2)
                self._correct(trip.id, on, "The bus did not run", status="missed")
            self.errors.append(PlantedError("late_correction", s.invoice))

    def _route_in_note(self, s: _School) -> str | None:
        notes = [b.note for b in self.bank if b.note.startswith(f"{s.invoice}. Route ")]
        return f"R{int(notes[0].split()[2]):03}" if notes else None

    def _bank_files(self) -> tuple[tuple[BankLine, ...], tuple[BankLine, ...]]:
        """The second copy repeats every line and adds one new, clean payment."""
        planted = {e.subject_id for e in self.errors}
        new = max(
            (b for b in self.bank if b.bank_ref not in planted),
            key=lambda b: (b.paid_on, b.bank_ref),
        )
        first = sorted((b for b in self.bank if b != new), key=lambda b: (b.paid_on, b.bank_ref))
        late = replace(new, paid_on=self.sent + timedelta(days=19))
        self.errors.append(PlantedError("repeat_bank_file", new.bank_ref))
        return tuple(first), (*first, late)
