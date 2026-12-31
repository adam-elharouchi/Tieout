"""What the queue and item pages show (DESIGN.md §1.1, §3.3, §8.1, §8.2). Reads only."""

import hashlib
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

import psycopg

from tieout.bank import twins
from tieout.corrections import REISSUE, Proposal, proposal, waiting_corrections
from tieout.matching.evidence import (
    Facts,
    invoice_facts,
    invoice_states,
    payment,
    saved_suggestions,
)
from tieout.matching.rules import (
    INVOICE_NUMBER,
    Applied,
    InvoiceState,
    MissedTrip,
    Payment,
    Suggestion,
    decide,
)
from tieout.money import dollars
from tieout.review import AUTO, live_entries
from tieout.web.forms import Choosable

Books = Mapping[str, InvoiceState]
Conn = psycopg.Connection


@dataclass(frozen=True)
class Row:
    id: int
    who: str
    why: str
    on: date
    cents: int
    seen: str = ""
    decided_today: bool = False


@dataclass(frozen=True)
class Figure:
    label: str
    cents: int
    total: bool = False


@dataclass(frozen=True)
class Day:
    on: date
    route: str
    says: str
    fixed: str = ""


@dataclass(frozen=True)
class Choice:
    invoice: str
    about: str
    applies: int


@dataclass(frozen=True)
class Option:
    """One suggestion the person can accept. key changes if what it would post changes."""

    key: str
    lines: tuple[Applied, ...]
    reason: str
    choices: tuple[Choice, ...]


@dataclass(frozen=True)
class EditLine:
    invoice: str
    about: str
    owes: int
    amount: str  # as typed, so a mistake is shown back unchanged
    trips: tuple[tuple[str, str, int, bool], ...]  # trip, label, cents, ticked


@dataclass
class ItemPage:
    id: int
    kind: str
    state: str
    round: int
    who: str
    title: str
    payment: tuple[str, date, int, str] | None = None  # payer, date, cents, note
    figures: list[Figure] = field(default_factory=list)
    days: list[Day] = field(default_factory=list)
    other_days: list[Day] = field(default_factory=list)
    log_note: str = ""
    suggestion: str = ""
    by_ai: bool = False
    pick: Literal["", "one", "each"] = ""  # a set to choose, or a tick for each invoice
    options: list[Option] = field(default_factory=list)
    accept: str = ""
    action: str = ""  # credit or reissue, for a correction
    decisions: list[str] = field(default_factory=list)
    live: bool = False  # it has a posting that can be reversed

    @property
    def waiting(self) -> bool:
        return self.state in ("queue", "reopened")


def key_of(lines: Iterable[Applied]) -> str:
    """Names exactly what would post, so Accept can't post something the page didn't show."""
    text = "|".join(
        f"{x.invoice_id}:{x.cents}:{','.join(f'{t.trip_id}={t.cents}' for t in x.credited)}"
        for x in lines
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# The queue


def queue(conn: Conn, copy_id: int) -> list[Row]:
    """Everything waiting for a person, in the order it arrived."""
    books, flagged = invoice_states(conn, copy_id), twins(conn, copy_id)
    seen = _last_decisions(conn, copy_id)
    rows = []
    for item_id, state, round_no, customer_id, customer, payer, on, cents, note, ai in conn.execute(
        "SELECT i.id, i.state, i.round, p.customer_id, c.name, b.payer_name, b.paid_on,"
        " b.amount_cents, b.note, EXISTS (SELECT 1 FROM suggestions s"
        "   WHERE s.copy_id = i.copy_id AND s.item_id = i.id AND s.rule_no = 5)"
        " FROM items i JOIN payments p ON p.copy_id = i.copy_id AND p.item_id = i.id"
        " JOIN bank_lines b"
        "   ON b.copy_id = p.copy_id AND b.file_id = p.file_id AND b.line_no = p.line_no"
        " LEFT JOIN customers c ON c.copy_id = p.copy_id AND c.id = p.customer_id"
        " WHERE i.copy_id = %s AND i.state IN ('queue', 'reopened') ORDER BY i.id",
        (copy_id,),
    ).fetchall():
        if state == "reopened" and live_entries(conn, copy_id, item_id):
            why = "Posted, then sent back"
        else:
            found = Payment(customer_id, cents, note, item_id in flagged)
            why = _why(found, payer, books, ai and round_no == 1)
        rows.append(_row(item_id, customer or payer or "No name", why, on, cents, seen))
    for item_id in waiting_corrections(conn, copy_id):
        found = proposal(conn, copy_id, item_id)
        assert found is not None
        number = found.invoice_id
        ran = _trips(len(found.trips))
        rows.append(
            _row(
                item_id,
                invoice_facts(conn, copy_id, [number])[number].customer,
                f"Billed for {ran} that didn't run" if found.trips else "Credited, then sent back",
                _corrected_on(conn, copy_id, item_id),
                -found.credit_cents,
                seen,
            )
        )
    return rows


def _row(
    item_id: int,
    who: str,
    why: str,
    on: date,
    cents: int,
    seen: Mapping[int, tuple[str, str, datetime]],
) -> Row:
    if item_id not in seen:
        return Row(item_id, who, why, on, cents)
    kind, by, at = seen[item_id]
    at = at.astimezone()
    did = {"reject": "Rejected", "disagree": "Sent back", "reverse": "Reversed"}[kind]
    text = f"{did} by {by}, {at:%b} {at.day}, {_clock(at)}"
    return Row(item_id, who, why, on, cents, text, at.date() == date.today())


def _why(found: Payment, payer: str, books: Books, has_ai_answer: bool) -> str:
    decision = decide(found, books)
    if found.customer_id is None:
        if payer:
            return "Unknown payer name"
        return "No name, but it has a note" if found.note else "No name and no note"
    if any(books[n].customer_id != found.customer_id for n in decision.named):
        return "Names another customer's invoice"
    if found.is_twin:
        return "Possible duplicate payment"
    match decision.rule:
        case 1:
            return "One invoice fits"
        case 2 if len(decision.suggestions) > 1:
            return "Two invoices for this amount"
        case 2:
            [line] = decision.suggestions[0].lines
            gap = books[line.invoice_id].open_cents - found.amount_cents
            if line.invoice_id not in decision.named:
                return "Names a cancelled invoice"
            return f"{dollars(abs(gap))} {'short' if gap > 0 else 'over'}"
        case 3:
            return "One invoice fits" if found.note else "No note, one invoice fits"
        case 4:
            n = len(decision.suggestions[0].lines)
            text = (
                "several sets add up" if len(decision.suggestions) > 1 else f"{n} invoices add up"
            )
            return text.capitalize() if found.note else f"No note, {text}"
    return "Unclear note, AI suggestion" if has_ai_answer else "Unclear note"


def _last_decisions(conn: Conn, copy_id: int) -> dict[int, tuple[str, str, datetime]]:
    rows = conn.execute(
        "SELECT DISTINCT ON (d.item_id) d.item_id, d.kind, d.decided_by, d.decided_at"
        " FROM decisions d JOIN items i ON i.copy_id = d.copy_id AND i.id = d.item_id"
        " WHERE d.copy_id = %s AND i.state IN ('queue', 'reopened')"
        " ORDER BY d.item_id, d.round DESC",
        (copy_id,),
    ).fetchall()
    return {item_id: (kind, by, at) for item_id, kind, by, at in rows}


# One item


def item(conn: Conn, copy_id: int, item_id: int) -> ItemPage | None:
    head = conn.execute(
        "SELECT kind, state, round FROM items WHERE copy_id = %s AND id = %s", (copy_id, item_id)
    ).fetchone()
    if head is None:
        return None
    if head[0] == "correction":
        page = _correction(conn, copy_id, item_id, *head)
    else:
        page = _payment(conn, copy_id, item_id, *head)
    page.live = bool(live_entries(conn, copy_id, item_id))
    page.decisions = _log(conn, copy_id, item_id)
    return page


def _payment(
    conn: Conn, copy_id: int, item_id: int, kind: str, state: str, round_no: int
) -> ItemPage:
    row = conn.execute(
        "SELECT c.name, b.payer_name, b.paid_on, b.amount_cents, b.note FROM payments p"
        " JOIN bank_lines b USING (copy_id, file_id, line_no)"
        " LEFT JOIN customers c ON c.copy_id = p.copy_id AND c.id = p.customer_id"
        " WHERE p.copy_id = %s AND p.item_id = %s",
        (copy_id, item_id),
    ).fetchone()
    assert row is not None
    customer, payer, on, cents, note = row
    found, books = payment(conn, copy_id, item_id), invoice_states(conn, copy_id)
    page = ItemPage(item_id, kind, state, round_no, customer or payer or "No name", "Payment")
    page.payment = (payer, on, cents, note)

    if live_entries(conn, copy_id, item_id):
        _show_posting(conn, copy_id, item_id, page, cents)
        return page

    saved = saved_suggestions(conn, copy_id, item_id) if page.waiting else []
    named = [
        n for n in dict.fromkeys(m.upper() for m in INVOICE_NUMBER.findall(note)) if n in books
    ]
    numbers = list(dict.fromkeys(x.invoice_id for _, s in saved for x in s.lines))
    if not saved or saved[0][0] == 5:
        own = [
            n
            for n, x in books.items()
            if found.customer_id and x.customer_id == found.customer_id and x.open_cents > 0
        ]
        numbers = sorted({*numbers, *named, *own}) if len(named) != 1 else named
    facts = invoice_facts(conn, copy_id, numbers)
    ai = bool(saved) and saved[0][0] == 5
    why = _why(found, payer, books, ai)
    page.title = f"Payment, {why[0].lower() if why[1:2].islower() else why[0]}{why[1:]}"
    page.figures = _figures(numbers, facts, books, found, [s for _, s in saved])
    _trip_log(conn, copy_id, numbers, note, page)
    if saved:
        _suggest(page, saved, facts, books, found, named)
    return page


def _figures(
    numbers: list[str],
    facts: Mapping[str, Facts],
    books: Books,
    found: Payment,
    saved: list[Suggestion],
) -> list[Figure]:
    if not numbers:
        return []
    either_or = len(saved) > 1 and all(len(s.lines) == 1 for s in saved)
    shown = numbers[:1] if either_or else numbers  # the choices below list the others
    out = []
    for n in shown:
        f = facts[n]
        whose = "" if f.customer_id == found.customer_id else f", {f.customer}"
        about = f"sent {day(f.sent)}" if len(shown) == 1 else f.school or f"sent {day(f.sent)}"
        out.append(Figure(f"{n}{whose}, {about}, still owes", books[n].open_cents))
    left = sum(x.cents for x in out) - found.amount_cents
    out.append(Figure("This payment", -found.amount_cents))
    if left < 0:
        label = "Over by"
    elif not left:
        label = "Difference"
    else:
        label = "Short by" if len(shown) == 1 else "Open after this payment"
    return [*out, Figure(label, abs(left), total=True)]


def _suggest(
    page: ItemPage,
    saved: list[tuple[int, Suggestion]],
    facts: Mapping[str, Facts],
    books: Books,
    found: Payment,
    named: list[str],
) -> None:
    page.by_ai = saved[0][0] == 5
    page.pick = "each" if page.by_ai else "one" if len(saved) > 1 else ""
    for _, s in saved:
        choices = tuple(
            Choice(x.invoice_id, _about(x.invoice_id, facts, named, books), x.cents)
            for x in s.lines
        )
        page.options.append(Option(key_of(s.lines), s.lines, s.reason, choices))
    if page.by_ai:
        page.suggestion = saved[0][1].reason
        if len(saved) > 1:
            page.suggestion += f" {len(saved)} sets add up. Tick every invoice in one set."
    elif not page.pick:
        page.suggestion = _wording(saved[0][1], facts, books, found)
    elif len(named) == 1 and named[0] in facts:
        month = f"{facts[named[0]].sent:%B}"
        others = [n for n in facts if n != named[0]]
        other = f"{facts[others[0]].sent:%B}" if others else month
        page.suggestion = (
            f"The note names {month}'s invoice, but {other}'s is for the same amount."
            " They may have typed the wrong month. Choose one."
            if len(others) == 1 and other != month
            else f"The note names {named[0]}, but another open invoice is for the same amount."
            " Choose one."
        )
    else:
        page.suggestion = "More than one set of open invoices adds up to this amount. Choose one."
    applied, credit = saved[0][1].lines, sum(x.credit_cents for x in saved[0][1].lines)
    page.accept = f"Accept: apply {dollars(sum(x.cents for x in applied))}"
    if credit:
        page.accept += f", credit {dollars(credit)}"


def _wording(s: Suggestion, facts: Mapping[str, Facts], books: Books, found: Payment) -> str:
    """What it would do, what stays open, and why (§8.1)."""
    applied = sum(x.cents for x in s.lines)
    numbers = [x.invoice_id for x in s.lines]
    where = numbers[0] if len(numbers) == 1 else f"{', '.join(numbers[:-1])} and {numbers[-1]}"
    parts = []
    if "was cancelled and replaced by" in s.reason:
        parts.append(s.reason.split(". ")[0] + ".")
    credited = [t for x in s.lines for t in x.credited]
    credit = sum(t.cents for t in credited)
    text = f"Apply {dollars(applied)} to {where}"
    if credit:
        text += f" and credit {dollars(credit)} for the {_trips(len(credited))} that didn't run"
    parts.append(f"{text}.")
    still_open = sum(books[n].open_cents for n in numbers) - applied - credit
    if still_open:
        missed = any(books[n].missed for n in numbers)
        why = (
            ", because the trip log doesn't support the rest"
            if credit
            else ". The trips that didn't run are credited separately"
            if missed
            else ", because the trip log shows no missed trips"
        )
        parts.append(f"That leaves {dollars(still_open)} open{why}.")
    if over := found.amount_cents - applied:
        parts.append(f"The extra {dollars(over)} stays unapplied.")
    if not still_open and not over:
        parts.append(s.reason)
    return " ".join(parts)


def _about(
    number: str, facts: Mapping[str, Facts], named: list[str], books: Books, owes: int | None = None
) -> str:
    f = facts[number]
    parts = [f.school, f"{f.sent:%B}"] if f.school else [f"{f.sent:%B}"]
    if number in named:
        parts.append("named in the note")
    parts.append(f"owes {dollars(books[number].open_cents if owes is None else owes)}")
    return ", ".join(parts)


def _correction(
    conn: Conn, copy_id: int, item_id: int, kind: str, state: str, round_no: int
) -> ItemPage:
    found = proposal(conn, copy_id, item_id)
    assert found is not None
    number = found.invoice_id
    f = invoice_facts(conn, copy_id, [number])[number]
    listed = [
        MissedTrip(*row)
        for row in conn.execute(
            "SELECT t.trip_id, l.amount_cents FROM invoice_correction_trips t"
            " JOIN invoice_lines l USING (copy_id, invoice_id, trip_id)"
            " WHERE t.copy_id = %s AND t.item_id = %s ORDER BY t.trip_id",
            (copy_id, item_id),
        )
    ]
    ran = _trips(len(listed))
    page = ItemPage(
        item_id, kind, state, round_no, f.customer, f"Late correction, {ran} didn't run"
    )
    _trip_log(conn, copy_id, [number], "", page, only={t.trip_id for t in listed})
    if live_entries(conn, copy_id, item_id) or not page.waiting or not found.trips:
        _show_correction_posting(conn, copy_id, item_id, page, found)
        return page
    _propose(conn, copy_id, page, found, f)
    return page


def _propose(conn: Conn, copy_id: int, page: ItemPage, found: Proposal, f: Facts) -> None:
    number, credit = found.invoice_id, found.credit_cents
    ran = _trips(len(found.trips))
    page.action = found.action
    page.options = [Option(key_of([Applied(number, 0, found.trips)]), (), "", ())]
    if found.action == REISSUE:
        left = found.billed_cents - credit
        page.figures = [
            Figure(f"{number}, sent {day(f.sent)}, not paid yet", found.billed_cents),
            Figure(f"{ran} that didn't run", -credit),
            Figure(f"New invoice {number}R" if left else "Nothing left to bill", left, total=True),
        ]
        again = f" and send {number}R for {dollars(left)}, dated today" if left else ""
        page.suggestion = f"Cancel {number}{again}. No payment has arrived for the old one."
        page.accept = "Accept: cancel and send again" if left else "Accept: cancel it"
        return
    owes = invoice_states(conn, copy_id)[number].open_cents
    page.figures = [
        Figure(f"{number}, sent {day(f.sent)}, still owes", owes),
        Figure(f"{ran} that didn't run", -credit),
        Figure("Left open", owes - credit, total=True)
        if owes >= credit
        else Figure("Goes back to unapplied cash", credit - owes, total=True),
    ]
    page.suggestion = f"Credit {dollars(credit)} on {number} for the {ran} that didn't run."
    if owes >= credit:
        page.suggestion += (
            f" That leaves {dollars(owes - credit)} open." if owes > credit else " Nothing is left."
        )
    else:
        page.suggestion += (
            f" It only owes {dollars(owes)}, so {dollars(credit - owes)} of the cash on it goes"
            " back to unapplied cash."
        )
    page.accept = f"Accept: credit {dollars(credit)}"


# What was posted


def live_lines(conn: Conn, copy_id: int, item_id: int) -> tuple[dict[str, int], dict[str, int]]:
    """What this item has on each invoice now: cash applied, and credit."""
    cash: dict[str, int] = defaultdict(int)
    credit: dict[str, int] = defaultdict(int)
    for kind, number, cents in conn.execute(
        "SELECT e.kind, l.invoice_id, sum(l.credit_cents - l.debit_cents)::bigint"
        " FROM ledger_entries e JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        " WHERE e.copy_id = %s AND e.id = ANY(%s) AND l.account = 'accounts_receivable'"
        " GROUP BY e.kind, l.invoice_id ORDER BY l.invoice_id",
        (copy_id, live_entries(conn, copy_id, item_id)),
    ):
        (credit if kind == "credit" else cash)[number] += cents
    return dict(cash), dict(credit)


def live_credits(conn: Conn, copy_id: int, item_id: int) -> dict[str, list[MissedTrip]]:
    """The trips this item's posting credited."""
    out: dict[str, list[MissedTrip]] = defaultdict(list)
    for number, trip_id, cents in conn.execute(
        "SELECT t.invoice_id, t.trip_id, l.amount_cents FROM credited_trips t"
        " JOIN invoice_lines l USING (copy_id, invoice_id, trip_id)"
        " WHERE t.copy_id = %s AND t.entry_id = ANY(%s) AND t.released_by_entry_id IS NULL"
        " ORDER BY t.trip_id",
        (copy_id, live_entries(conn, copy_id, item_id)),
    ):
        out[number].append(MissedTrip(trip_id, cents))
    return out


def _balances_before(
    conn: Conn, copy_id: int, item_id: int, numbers: Iterable[str]
) -> dict[str, int]:
    """What each invoice owed just before this item's posting."""
    first = min(live_entries(conn, copy_id, item_id))
    rows = conn.execute(
        "SELECT invoice_id, sum(debit_cents - credit_cents)::bigint FROM ledger_lines"
        " WHERE copy_id = %s AND invoice_id = ANY(%s) AND entry_id < %s"
        " AND account = 'accounts_receivable' GROUP BY invoice_id",
        (copy_id, list(numbers), first),
    ).fetchall()
    return dict(rows)


def _show_posting(conn: Conn, copy_id: int, item_id: int, page: ItemPage, paid: int) -> None:
    cash, credit = live_lines(conn, copy_id, item_id)
    numbers = sorted({*cash, *credit})
    facts = invoice_facts(conn, copy_id, numbers)
    owed = _balances_before(conn, copy_id, item_id, numbers)
    page.figures = [
        Figure(
            f"{n}{'' if facts[n].customer == page.who else f', {facts[n].customer}'}"
            f", sent {day(facts[n].sent)}, owed",
            owed[n],
        )
        for n in numbers
    ]
    page.figures.append(Figure("Applied from this payment", -sum(cash.values())))
    if credit:
        page.figures.append(Figure("Credit", -sum(credit.values())))
    page.figures.append(Figure("Left open", sum(x.cents for x in page.figures), total=True))
    page.title = "Payment, posted"
    if left := paid - sum(cash.values()):
        page.title += f", {dollars(left)} unapplied"
    assert page.payment is not None
    _trip_log(conn, copy_id, numbers, page.payment[3], page)


def _show_correction_posting(
    conn: Conn, copy_id: int, item_id: int, page: ItemPage, found: Proposal
) -> None:
    cash, credit = live_lines(conn, copy_id, item_id)
    number = found.invoice_id
    if not credit:
        return  # reissued, or credited somewhere else: the decision log says which
    owed = _balances_before(conn, copy_id, item_id, [number])[number]
    page.figures = [Figure(f"{number}, owed", owed)]
    if back := -cash.get(number, 0):
        page.figures.append(Figure("Cash moved back to unapplied", back))
    page.figures.append(Figure("Credit", -credit[number]))
    page.figures.append(Figure("Left open", owed + back - credit[number], total=True))


# The trip log


def _trip_log(
    conn: Conn,
    copy_id: int,
    numbers: list[str],
    note: str,
    page: ItemPage,
    only: set[str] | None = None,
) -> None:
    """Every corrected trip on these invoices, then the other billed days on the same routes."""
    rows = conn.execute(
        "SELECT l.trip_id, l.service_date, l.route_id, c.status, c.corrected_by, c.day,"
        "   EXISTS (SELECT 1 FROM credited_trips t WHERE t.copy_id = l.copy_id"
        "     AND t.trip_id = l.trip_id AND t.released_by_entry_id IS NULL), l.amount_cents"
        " FROM invoice_lines l LEFT JOIN ("
        "   SELECT DISTINCT ON (trip_id) trip_id, status, corrected_by, corrected_at::date AS day"
        "   FROM trip_corrections WHERE copy_id = %(c)s AND status IS NOT NULL"
        "   ORDER BY trip_id, correction_no DESC) AS c ON c.trip_id = l.trip_id"
        " WHERE l.copy_id = %(c)s AND l.invoice_id = ANY(%(n)s)"
        " ORDER BY l.service_date, l.route_id",
        {"c": copy_id, "n": numbers},
    ).fetchall()
    routes = {route for trip, _, route, status, *_ in rows if status and _wanted(trip, only)}
    routes |= {route for _, _, route, *_ in rows if f"route {_route(route)} " in f"{note} ".lower()}
    credited = 0
    credited_trips = 0
    for trip, on, route, status, by, fixed_on, is_credited, cents in rows:
        if status and _wanted(trip, only):
            says = "Ran" if status == "ran" else "Missed"
            page.days.append(
                Day(on, f"Route {_route(route)}", says, f"{by}, {short_day(fixed_on)}")
            )
            if is_credited:
                credited_trips += 1
                credited += cents
        elif route in routes and not status:
            page.other_days.append(Day(on, f"Route {_route(route)}", "Ran"))
    if credited:
        one = credited_trips == 1
        page.log_note = (
            f"{'This trip was' if one else f'{credited_trips} of these trips were'}"
            f" already credited, {dollars(credited)}."
        )
    elif not numbers or page.days:
        return
    elif not rows:
        page.log_note = "The trip log doesn't go back that far."
    else:
        which = "this invoice" if len(numbers) == 1 else "these invoices"
        page.log_note = f"The trip log shows no missed trips on {which}."


def _wanted(trip_id: str, only: set[str] | None) -> bool:
    return only is None or trip_id in only


def _route(route_id: str) -> str:
    digits = route_id.lstrip("R").lstrip("0")
    return digits or route_id


# Edit


def choosable(conn: Conn, copy_id: int, item_id: int) -> dict[str, Choosable]:
    """The invoices Edit may use (§8.6): the payer's own, and any the note names.

    What this payment already has posted counts as free again, because Edit replaces it.
    """
    found, books = payment(conn, copy_id, item_id), invoice_states(conn, copy_id)
    cash, credit = live_lines(conn, copy_id, item_id)
    trips = live_credits(conn, copy_id, item_id)
    named = {n.upper() for n in INVOICE_NUMBER.findall(found.note)}
    out = {}
    for number, x in sorted(books.items()):
        owes = x.open_cents + cash.get(number, 0) + credit.get(number, 0)
        mine = found.customer_id is None or x.customer_id == found.customer_id
        if owes > 0 and (mine or number in named):
            missed = sorted({*x.missed, *trips.get(number, ())}, key=lambda t: t.trip_id)
            out[number] = Choosable(number, owes, tuple(missed))
    return out


def edit_lines(
    conn: Conn,
    copy_id: int,
    page: ItemPage,
    choices: Mapping[str, Choosable],
    typed: tuple[Mapping[str, str], set[str]] | None = None,
) -> list[EditLine]:
    """The rows of the Edit form. It starts from the posting or the one suggestion, if any.

    An AI suggestion, or a choice of two, starts empty: nothing is preselected (§8.2).
    """
    if typed is None:
        typed = {}, set()
        if page.live:
            cash, _ = live_lines(conn, copy_id, page.id)
            credits = live_credits(conn, copy_id, page.id)
            typed = (
                {n: dollars(c) for n, c in cash.items()},
                {t.trip_id for ts in credits.values() for t in ts},
            )
        elif page.options and not page.pick:
            lines = page.options[0].lines
            typed = (
                {x.invoice_id: dollars(x.cents) for x in lines},
                {t.trip_id for x in lines for t in x.credited},
            )
    amounts, ticked = typed
    assert page.payment is not None
    found, books = payment(conn, copy_id, page.id), invoice_states(conn, copy_id)
    facts = invoice_facts(conn, copy_id, list(choices))
    named = [n.upper() for n in INVOICE_NUMBER.findall(found.note)]
    labels = {
        trip_id: f"{short_day(on)}, Route {_route(route)}"
        for trip_id, on, route in conn.execute(
            "SELECT trip_id, service_date, route_id FROM invoice_lines"
            " WHERE copy_id = %s AND trip_id = ANY(%s)",
            (copy_id, [t.trip_id for c in choices.values() for t in c.trips]),
        )
    }
    out = []
    for number, c in choices.items():
        f = facts[number]
        about = _about(number, facts, named, books, c.owes)
        if f.customer_id != found.customer_id:
            about = f"{f.customer}, {about}"
        trips = tuple((t.trip_id, labels[t.trip_id], t.cents, t.trip_id in ticked) for t in c.trips)
        out.append(EditLine(number, about, c.owes, amounts.get(number, ""), trips))
    return out


# The decision log


def _log(conn: Conn, copy_id: int, item_id: int) -> list[str]:
    """Every decision on the item, oldest first, with what it posted."""
    posted: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for round_no, kind, cents in conn.execute(
        "SELECT e.round, e.kind, sum(l.credit_cents)::bigint FROM ledger_entries e"
        " JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        " WHERE e.copy_id = %s AND e.item_id = %s AND e.kind IN ('match', 'credit')"
        " AND l.account = 'accounts_receivable' GROUP BY e.round, e.kind",
        (copy_id, item_id),
    ):
        posted[round_no][kind] = cents
    replacement = conn.execute(
        "SELECT i.id FROM invoices i JOIN invoice_corrections c"
        " ON c.copy_id = i.copy_id AND c.invoice_id = i.replaces_id"
        " WHERE c.copy_id = %s AND c.item_id = %s",
        (copy_id, item_id),
    ).fetchone()
    out = []
    for round_no, kind, by, rule, at in conn.execute(
        "SELECT round, kind, decided_by, rule_no, decided_at FROM decisions"
        " WHERE copy_id = %s AND item_id = %s ORDER BY round",
        (copy_id, item_id),
    ):
        when = f"on {day(at.astimezone().date())} at {_clock(at.astimezone())}"
        did = _did(posted[round_no])
        match kind:
            case "accept" if by == AUTO and rule:
                out.append(f"Posted automatically by rule {rule} {when}. {did}")
            case "accept" if by == AUTO:
                out.append(f"Closed automatically {when}. The trips were credited elsewhere.")
            case "accept":
                if not did:
                    did = "The invoice was cancelled" + (
                        f" and {replacement[0]} was sent." if replacement else "."
                    )
                out.append(f"Accepted by {by} {when}. {did}")
            case "reject":
                out.append(f"Rejected by {by} {when}. It stayed in the queue.")
            case "disagree":
                out.append(f"Sent back by {by} {when}. Nothing in the ledger changed.")
            case "keep":
                out.append(f"Kept as posted by {by} {when}.")
            case "reverse":
                out.append(f"Reversed by {by} {when}. {did or 'It went back in the queue.'}")
    return out


def _did(cents: Mapping[str, int]) -> str:
    match, credit = cents.get("match", 0), cents.get("credit", 0)
    if match and credit:
        return f"{dollars(match)} was applied and {dollars(credit)} was credited."
    if match or credit:
        return f"{dollars(match or credit)} was {'applied' if match else 'credited'}."
    return ""


# Small things


def _corrected_on(conn: Conn, copy_id: int, item_id: int) -> date:
    row = conn.execute(
        "SELECT max(c.corrected_at)::date FROM invoice_correction_trips t"
        " JOIN trip_corrections c USING (copy_id, trip_id) WHERE t.copy_id = %s AND t.item_id = %s",
        (copy_id, item_id),
    ).fetchone()
    assert row is not None
    return row[0]


def _trips(n: int) -> str:
    return "1 trip" if n == 1 else f"{n} trips"


def day(value: date) -> str:
    return f"{value:%b} {value.day}, {value.year}"


def short_day(value: date) -> str:
    return f"{value:%b} {value.day}"


def _clock(at: datetime) -> str:
    return f"{at.hour % 12 or 12}:{at:%M} {'AM' if at.hour < 12 else 'PM'}"
