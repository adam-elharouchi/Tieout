"""What Operations changed in the trip log. The original trips are never edited (DESIGN.md §3.3)."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import psycopg

from tieout.ledger.posting import open_balance
from tieout.matching.evidence import missed_trips, saved_suggestions
from tieout.matching.rules import INVOICE_NUMBER, MissedTrip
from tieout.records import Correction

CREDIT, REISSUE = "credit", "reissue"


@dataclass(frozen=True)
class Proposal:
    """What accepting a correction would do right now."""

    invoice_id: str
    action: str
    trips: tuple[MissedTrip, ...]  # still missed, and not credited yet
    billed_cents: int

    @property
    def credit_cents(self) -> int:
        return sum(t.cents for t in self.trips)


def save_corrections(
    conn: psycopg.Connection, copy_id: int, corrections: Iterable[Correction]
) -> None:
    """Save them beside the original trips, oldest first."""
    counts: Counter[str] = Counter()
    with conn.transaction():
        for c in corrections:
            counts[c.trip_id] += 1
            conn.execute(
                "INSERT INTO trip_corrections (copy_id, trip_id, correction_no, route_id, bus_id,"
                " service_date, status, reason, corrected_by, corrected_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    copy_id,
                    c.trip_id,
                    counts[c.trip_id],
                    c.route_id,
                    c.bus_id,
                    c.service_date,
                    c.status,
                    c.reason,
                    c.corrected_by,
                    c.corrected_on,
                ),
            )


def proposal(conn: psycopg.Connection, copy_id: int, item_id: int) -> Proposal | None:
    """None if the item isn't a correction. The action is worked out again each time, because a
    payment can arrive after the item was queued.
    """
    rows = conn.execute(
        "SELECT c.invoice_id, t.trip_id FROM invoice_corrections c"
        " JOIN invoice_correction_trips t USING (copy_id, item_id)"
        " WHERE c.copy_id = %s AND c.item_id = %s",
        (copy_id, item_id),
    ).fetchall()
    if not rows:
        return None
    number = rows[0][0]
    listed = {trip_id for _, trip_id in rows}
    missed = missed_trips(conn, copy_id).get(number, [])
    return Proposal(
        number,
        _action(conn, copy_id, number),
        tuple(t for t in missed if t.trip_id in listed),
        _billed(conn, copy_id, number),
    )


def _billed(conn: psycopg.Connection, copy_id: int, number: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(sum(amount_cents), 0)::bigint FROM invoice_lines"
        " WHERE copy_id = %s AND invoice_id = %s",
        (copy_id, number),
    ).fetchone()
    assert row is not None
    return row[0]


def _action(conn: psycopg.Connection, copy_id: int, number: str) -> str:
    """Reissue only an untouched invoice that no payment names. Everything else gets a credit."""
    if open_balance(conn, copy_id, number) != _billed(conn, copy_id, number):
        return CREDIT
    notes = conn.execute(
        "SELECT b.note FROM payments p JOIN bank_lines b USING (copy_id, file_id, line_no)"
        " WHERE p.copy_id = %s AND b.note <> ''",
        (copy_id,),
    ).fetchall()
    named = {n.upper() for (note,) in notes for n in INVOICE_NUMBER.findall(note)}
    return CREDIT if number in named else REISSUE


def queue_corrections(conn: psycopg.Connection, copy_id: int) -> int:
    """Give each missed trip on a sent invoice one place in the queue. Returns the items added.

    A waiting payment whose suggestion already credits the trips is that place (§3.3). Items with
    nothing left to credit are closed. Safe to run at any time, and after every decision.
    """
    with conn.transaction():
        lock_corrections(conn, copy_id)
        missed = missed_trips(conn, copy_id)
        waiting = conn.execute(
            "SELECT i.id, i.state, i.round, t.trip_id FROM items i"
            " JOIN invoice_correction_trips t ON t.copy_id = i.copy_id AND t.item_id = i.id"
            " WHERE i.copy_id = %s AND i.state IN ('queue', 'reopened')",
            (copy_id,),
        ).fetchall()
        covered = _on_payments(conn, copy_id, missed)
        still_missed = {t.trip_id for trips in missed.values() for t in trips}
        _close_finished(conn, copy_id, waiting, still_missed)

        listed = {trip_id for *_, trip_id in waiting}
        added = 0
        for number, trips in sorted(missed.items()):
            new = [t for t in trips if t.trip_id not in listed and t.trip_id not in covered]
            if new:
                _add_item(conn, copy_id, number, new)
                added += 1
        return added


def lock_corrections(conn: psycopg.Connection, copy_id: int) -> None:
    """One at a time in a copy, until the transaction ends. Always taken before any row lock."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('fix ' || %s, 0))", (copy_id,))


def waiting_corrections(conn: psycopg.Connection, copy_id: int) -> list[int]:
    """The correction items to show in the queue. One is left out while a payment has its credit."""
    missed = missed_trips(conn, copy_id)
    covered = _on_payments(conn, copy_id, missed)
    open_trips = [t.trip_id for ts in missed.values() for t in ts if t.trip_id not in covered]
    rows = conn.execute(
        "SELECT i.id FROM items i WHERE i.copy_id = %s AND i.kind = 'correction'"
        " AND (i.state = 'reopened' OR i.state = 'queue' AND EXISTS ("
        "   SELECT 1 FROM invoice_correction_trips t WHERE t.copy_id = i.copy_id"
        "   AND t.item_id = i.id AND t.trip_id = ANY(%s))) ORDER BY i.id",
        (copy_id, open_trips),
    ).fetchall()
    return [row[0] for row in rows]


def _on_payments(
    conn: psycopg.Connection, copy_id: int, missed: Mapping[str, Iterable[MissedTrip]]
) -> set[str]:
    """Trips that a waiting payment's suggestion would credit, as the page shows it now."""
    payments = conn.execute(
        "SELECT DISTINCT i.id FROM items i"
        " JOIN suggestions s ON s.copy_id = i.copy_id AND s.item_id = i.id"
        " JOIN suggestion_lines l ON l.copy_id = s.copy_id AND l.suggestion_id = s.id"
        " WHERE i.copy_id = %s AND i.state = 'queue' AND i.round = 1 AND l.invoice_id = ANY(%s)",
        (copy_id, list(missed)),
    ).fetchall()
    return {
        t.trip_id
        for (item_id,) in payments
        for _, suggestion in saved_suggestions(conn, copy_id, item_id)
        for line in suggestion.lines
        for t in line.credited
    }


def _add_item(
    conn: psycopg.Connection, copy_id: int, number: str, trips: Iterable[MissedTrip]
) -> None:
    row = conn.execute(
        "INSERT INTO items (copy_id, kind, state) VALUES (%s, 'correction', 'queue') RETURNING id",
        (copy_id,),
    ).fetchone()
    assert row is not None
    conn.execute(
        "INSERT INTO invoice_corrections (copy_id, item_id, invoice_id, action)"
        " VALUES (%s, %s, %s, %s)",
        (copy_id, row[0], number, _action(conn, copy_id, number)),
    )
    for t in trips:
        conn.execute(
            "INSERT INTO invoice_correction_trips VALUES (%s, %s, %s, %s)",
            (copy_id, row[0], number, t.trip_id),
        )


def _close_finished(
    conn: psycopg.Connection,
    copy_id: int,
    waiting: Iterable[tuple[int, str, int, str]],
    still_missed: set[str],
) -> None:
    """Close queued items whose trips were all credited elsewhere. The log says 'auto' did it."""
    left: Counter[tuple[int, int]] = Counter()
    for item_id, state, round_no, trip_id in waiting:
        if state == "queue":
            left[item_id, round_no] += trip_id in still_missed
    for (item_id, round_no), trips in left.items():
        if trips:
            continue
        # Skip one that somebody is deciding right now. The next run closes it.
        free = conn.execute(
            "SELECT 1 FROM items WHERE copy_id = %s AND id = %s AND round = %s"
            " FOR UPDATE SKIP LOCKED",
            (copy_id, item_id, round_no),
        ).fetchone()
        if free:
            conn.execute(
                "INSERT INTO decisions (copy_id, item_id, round, kind, decided_by)"
                " VALUES (%s, %s, %s, 'accept', 'auto')",
                (copy_id, item_id, round_no),
            )
            conn.execute(
                "UPDATE items SET state = 'posted', round = round + 1"
                " WHERE copy_id = %s AND id = %s",
                (copy_id, item_id),
            )
