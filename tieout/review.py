"""Every decision about a payment or a late correction (DESIGN.md §3.3, §6.3, §7, ADR-0003).

Each decision is one transaction: the decision, its postings and the item's new state are all
saved, or none are. A decision names the round the person was looking at. If someone decided that
round first, nothing is written, and the person sees that decision instead.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from tieout.bank import partial_files
from tieout.billing import Invoice, InvoiceLine
from tieout.corrections import CREDIT, Proposal, lock_corrections, proposal, queue_corrections
from tieout.ledger.invariants import totals
from tieout.ledger.posting import (
    LedgerOff,
    PostingRefused,
    cash_applied,
    open_balance,
    post_credit,
    post_invoice,
    post_match,
    post_unapply,
    reverse,
)
from tieout.matching.evidence import invoice_states, payment
from tieout.matching.rules import Applied, decide

AUTO = "auto"


@dataclass(frozen=True)
class Decided:
    round: int
    kind: str
    by: str
    at: datetime
    rule: int | None


@dataclass(frozen=True)
class Outcome:
    """saved is False when someone else, or an earlier press, had already decided this round."""

    decision: Decided
    saved: bool


def accept(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    by: str,
    lines: Sequence[Applied],
    reason: str,
    rule: int | None = None,
) -> Outcome:
    """Apply a payment, and credit any missed trips with it."""
    with conn.transaction():
        state, earlier = _claim(conn, copy_id, item_id, round_no, "accept", by, rule)
        if earlier:
            return earlier
        if state == "posted" or _live_entries(conn, copy_id, item_id):
            raise PostingRefused("This payment is already posted. Keep it, or reverse it first.")
        _post_lines(conn, copy_id, item_id, round_no, lines, reason)
        return _finish(conn, copy_id, item_id, round_no, "posted")


def accept_correction(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    by: str,
    action: str,
    today: date,
) -> Outcome:
    """Credit an invoice, or cancel and reissue it. action is what the person saw on the page."""
    with conn.transaction():
        state, earlier = _claim(conn, copy_id, item_id, round_no, "accept", by)
        if earlier:
            return earlier
        found = proposal(conn, copy_id, item_id)
        if found is None or state == "posted" or _live_entries(conn, copy_id, item_id):
            raise PostingRefused("There's no waiting correction here.")
        if not found.trips:
            raise PostingRefused("These trips were already credited.")
        if found.action != action:
            raise PostingRefused("A payment has arrived since you opened this. Open it again.")
        if action == CREDIT:
            _credit(conn, copy_id, item_id, round_no, found)
        else:
            _reissue(conn, copy_id, item_id, round_no, found, today)
        return _finish(conn, copy_id, item_id, round_no, "posted")


def _credit(
    conn: psycopg.Connection, copy_id: int, item_id: int, round_no: int, found: Proposal
) -> None:
    """If the invoice doesn't owe that much any more, the extra cash comes off it first."""
    number, reason = found.invoice_id, "The trip log was corrected after billing"
    extra = found.credit_cents - open_balance(conn, copy_id, number)
    if extra > cash_applied(conn, copy_id, number):
        raise PostingRefused(f"{number} doesn't have enough left to credit.")
    if extra > 0:
        post_unapply(conn, copy_id, item_id, round_no, number, extra, reason)
    trips = [t.trip_id for t in found.trips]
    post_credit(conn, copy_id, item_id, round_no, number, trips, reason)


def _reissue(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    found: Proposal,
    today: date,
) -> None:
    """Reverse the invoice and send a new one without the missed trips, dated today."""
    number = found.invoice_id
    row = conn.execute(
        "SELECT i.customer_id, e.id FROM invoices i JOIN ledger_entries e"
        " ON e.copy_id = i.copy_id AND e.invoice_id = i.id AND e.kind = 'invoice'"
        " WHERE i.copy_id = %s AND i.id = %s",
        (copy_id, number),
    ).fetchone()
    assert row is not None
    reason = "Cancelled: the trip log was corrected after billing"
    reverse(conn, copy_id, row[1], reason, round_no, decided_item=item_id)
    lines = conn.execute(
        "SELECT trip_id, route_id, service_date, amount_cents FROM invoice_lines"
        " WHERE copy_id = %s AND invoice_id = %s AND trip_id <> ALL(%s) ORDER BY trip_id",
        (copy_id, number, [t.trip_id for t in found.trips]),
    ).fetchall()
    if lines:
        new = Invoice(f"{number}R", row[0], today, tuple(InvoiceLine(*x) for x in lines))
        post_invoice(conn, copy_id, new, replaces=number)


def reject(conn: psycopg.Connection, copy_id: int, item_id: int, round_no: int, by: str) -> Outcome:
    """Drop the suggestion. The payment stays in the queue."""
    with conn.transaction():
        state, earlier = _claim(conn, copy_id, item_id, round_no, "reject", by)
        if earlier:
            return earlier
        if state not in ("queue", "reopened") or _live_entries(conn, copy_id, item_id):
            raise PostingRefused("Only a payment that's waiting in the queue can be rejected.")
        return _finish(conn, copy_id, item_id, round_no, state)


def disagree(
    conn: psycopg.Connection, copy_id: int, item_id: int, round_no: int, by: str
) -> Outcome:
    """Send a posted payment back for another look. The ledger doesn't change yet."""
    with conn.transaction():
        state, earlier = _claim(conn, copy_id, item_id, round_no, "disagree", by)
        if earlier:
            return earlier
        if state != "posted":
            raise PostingRefused("Only a posted payment can be disagreed with.")
        if not _live_entries(conn, copy_id, item_id):
            raise PostingRefused("This can't be reversed. Correct the trip log again instead.")
        return _finish(conn, copy_id, item_id, round_no, "reopened")


def keep(conn: psycopg.Connection, copy_id: int, item_id: int, round_no: int, by: str) -> Outcome:
    """After a second look, the posting was right."""
    with conn.transaction():
        state, earlier = _claim(conn, copy_id, item_id, round_no, "keep", by)
        if earlier:
            return earlier
        if state != "reopened" or not _live_entries(conn, copy_id, item_id):
            raise PostingRefused("There's no reopened posting to keep.")
        return _finish(conn, copy_id, item_id, round_no, "posted")


def reverse_and_repost(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    by: str,
    reason: str,
    lines: Sequence[Applied] = (),
) -> Outcome:
    """Cancel a reopened posting. With lines, post the right one too. Without, it stays reopened."""
    with conn.transaction():
        state, earlier = _claim(conn, copy_id, item_id, round_no, "reverse", by)
        if earlier:
            return earlier
        entries = _live_entries(conn, copy_id, item_id)
        if state != "reopened" or not entries:
            raise PostingRefused("There's no reopened posting to reverse.")
        for entry_id in entries:
            reverse(conn, copy_id, entry_id, reason, round_no)
        if lines:
            _post_lines(conn, copy_id, item_id, round_no, lines, reason)
        return _finish(conn, copy_id, item_id, round_no, "posted" if lines else "reopened")


def fix_posting(
    conn: psycopg.Connection, copy_id: int, entry_id: int, by: str, reason: str
) -> list[int]:
    """For the fix command: undo a broken posting while the totals don't tie (§10).

    Everything the item still has posted is reversed, and it's reopened for a person. Returns the
    entries it reversed. Needs the owner login.
    """
    with conn.transaction():
        row = conn.execute(
            "SELECT kind, item_id FROM ledger_entries WHERE copy_id = %s AND id = %s",
            (copy_id, entry_id),
        ).fetchone()
        if row is None:
            raise PostingRefused(f"There's no entry {entry_id}.")
        kind, item_id = row
        if kind not in ("match", "credit", "unapply"):
            raise PostingRefused(
                f"Entry {entry_id} is of kind {kind}. This command only fixes what a decision"
                " posted: a match, a credit or an unapply."
            )
        if not totals(conn, copy_id).off_by:
            raise PostingRefused("The totals tie. Use Disagree on the item's page instead.")
        lock_corrections(conn, copy_id)
        _, round_no = _lock(conn, copy_id, item_id)
        entries = _live_entries(conn, copy_id, item_id)
        if entry_id not in entries:
            raise PostingRefused(f"Entry {entry_id} was already reversed.")
        _claim(conn, copy_id, item_id, round_no, "reverse", by)
        for live in entries:
            reverse(conn, copy_id, live, reason, round_no, repair=True)
        _finish(conn, copy_id, item_id, round_no, "reopened")
        return entries


def decision(conn: psycopg.Connection, copy_id: int, item_id: int, round_no: int) -> Decided | None:
    """What was decided in this round, if anything. The page asks this after a lost connection."""
    row = conn.execute(
        "SELECT round, kind, decided_by, decided_at, rule_no FROM decisions"
        " WHERE copy_id = %s AND item_id = %s AND round = %s",
        (copy_id, item_id, round_no),
    ).fetchone()
    return Decided(*row) if row else None


def match_new_payments(conn: psycopg.Connection, copy_id: int) -> Counter[int]:
    """Post what rule 1 allows, then queue the rest with suggestions. Returns a count per rule.

    Rule 1 goes over every payment first, so no suggestion uses an invoice that's about to be
    paid. Each payment is its own transaction, and a second run carries on where one stopped.
    Payments from a partly loaded file wait.
    """
    if not conn.autocommit:
        raise RuntimeError("Matching needs an autocommit connection.")
    waiting = [
        row[0]
        for row in conn.execute(
            "SELECT i.id FROM items i JOIN payments p ON p.copy_id = i.copy_id AND p.item_id = i.id"
            " WHERE i.copy_id = %s AND i.state = 'open' AND p.file_id <> ALL(%s) ORDER BY i.id",
            (copy_id, [f.file_id for f in partial_files(conn, copy_id)]),
        )
    ]
    counts: Counter[int] = Counter()
    left = []
    for item_id in waiting:
        if rule := _try(conn, copy_id, item_id, last_look=False):
            counts[rule] += 1
        else:
            left.append(item_id)
    for item_id in left:
        if rule := _try(conn, copy_id, item_id, last_look=True):
            counts[rule] += 1
    return counts


def _try(conn: psycopg.Connection, copy_id: int, item_id: int, last_look: bool) -> int | None:
    """If a person pays the invoice first, the payment gets another look instead of an error.

    Refused on the last look too, it stays open, and the next run picks it up.
    """
    try:
        return _work(conn, copy_id, item_id, last_look)
    except LedgerOff:
        raise
    except PostingRefused:
        return None


def _work(conn: psycopg.Connection, copy_id: int, item_id: int, last_look: bool) -> int | None:
    """Post the payment, or queue it on the last look. Returns the rule, or None if undecided."""
    with conn.transaction():
        state, round_no = _lock(conn, copy_id, item_id)
        if state != "open":
            return None  # another run got here first
        found = decide(payment(conn, copy_id, item_id), invoice_states(conn, copy_id, last_look))
        if found.posts:
            [suggestion] = found.suggestions
            _claim(conn, copy_id, item_id, round_no, "accept", AUTO, found.rule)
            _post_lines(conn, copy_id, item_id, round_no, suggestion.lines, suggestion.reason)
            _set_state(conn, copy_id, item_id, "posted")
            return found.rule
        if not last_look:
            return None
        for s in found.suggestions:
            row = conn.execute(
                "INSERT INTO suggestions (copy_id, item_id, rule_no, reason)"
                " VALUES (%s, %s, %s, %s) RETURNING id",
                (copy_id, item_id, found.rule, s.reason),
            ).fetchone()
            assert row is not None
            for x in s.lines:
                conn.execute(
                    "INSERT INTO suggestion_lines VALUES (%s, %s, %s, %s, %s)",
                    (copy_id, row[0], x.invoice_id, x.cents, x.credit_cents),
                )
        conn.execute(
            "UPDATE items SET state = 'queue' WHERE copy_id = %s AND id = %s", (copy_id, item_id)
        )
        return found.rule


def _lock(conn: psycopg.Connection, copy_id: int, item_id: int) -> tuple[str, int]:
    """The item's state and round. Nobody else can decide it until this transaction ends."""
    row = conn.execute(
        "SELECT i.state, i.round, p.file_id FROM items i LEFT JOIN payments p"
        " ON p.copy_id = i.copy_id AND p.item_id = i.id"
        " WHERE i.copy_id = %s AND i.id = %s FOR UPDATE OF i",
        (copy_id, item_id),
    ).fetchone()
    if row is None:
        raise PostingRefused(f"There's no item {item_id}.")
    for f in partial_files(conn, copy_id):
        if f.file_id == row[2]:
            raise PostingRefused(f"{f.done} of {f.expected} loaded. Load the bank file again.")
    return row[0], row[1]


def _claim(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    kind: str,
    by: str,
    rule: int | None = None,
) -> tuple[str, Outcome | None]:
    """Lock the item and save the decision, or return the one that's already there."""
    if by != AUTO:
        lock_corrections(conn, copy_id)
    state, current = _lock(conn, copy_id, item_id)
    if made := decision(conn, copy_id, item_id, round_no):
        return state, Outcome(made, saved=False)
    if round_no != current:
        raise PostingRefused("This item has changed. Open it again.")
    conn.execute(
        "INSERT INTO decisions (copy_id, item_id, round, kind, decided_by, rule_no)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (copy_id, item_id, round_no, kind, by, rule),
    )
    return state, None


def _finish(
    conn: psycopg.Connection, copy_id: int, item_id: int, round_no: int, state: str
) -> Outcome:
    _set_state(conn, copy_id, item_id, state)
    queue_corrections(conn, copy_id)
    made = decision(conn, copy_id, item_id, round_no)
    assert made is not None
    return Outcome(made, saved=True)


def _set_state(conn: psycopg.Connection, copy_id: int, item_id: int, state: str) -> None:
    conn.execute(
        "UPDATE items SET state = %s, round = round + 1 WHERE copy_id = %s AND id = %s",
        (state, copy_id, item_id),
    )


def _post_lines(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    lines: Sequence[Applied],
    reason: str,
) -> None:
    applied = {x.invoice_id: x.cents for x in lines}
    credited = [x for x in lines if x.credited]
    if len(applied) != len(lines):
        raise PostingRefused("Each invoice can be listed only once.")
    if any(type(cents) is not int or cents <= 0 for cents in applied.values()):
        raise PostingRefused("Every amount has to be more than zero.")
    if len(credited) > 1:
        raise PostingRefused("One decision can credit one invoice.")
    post_match(conn, copy_id, item_id, round_no, applied, reason)
    for x in credited:
        trips = [t.trip_id for t in x.credited]
        post_credit(conn, copy_id, item_id, round_no, x.invoice_id, trips, reason)


def _live_entries(conn: psycopg.Connection, copy_id: int, item_id: int) -> list[int]:
    """The item's postings that can still be reversed, newest first."""
    rows = conn.execute(
        "SELECT e.id FROM ledger_entries e WHERE e.copy_id = %s AND e.item_id = %s"
        " AND e.kind IN ('match', 'credit', 'unapply') AND NOT EXISTS ("
        "   SELECT 1 FROM ledger_entries r"
        "   WHERE r.copy_id = e.copy_id AND r.reverses_entry_id = e.id)"
        " ORDER BY e.id DESC",
        (copy_id, item_id),
    ).fetchall()
    return [row[0] for row in rows]
