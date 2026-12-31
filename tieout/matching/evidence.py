"""Read what the matching rules need from the database. Reads only."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

import psycopg

from tieout.bank import twins
from tieout.matching.rules import Applied, InvoiceState, MissedTrip, Payment, Suggestion, decide


@dataclass(frozen=True)
class Facts:
    customer_id: str
    customer: str
    sent: date
    school: str


def invoice_states(
    conn: psycopg.Connection, copy_id: int, with_missed: bool = True
) -> dict[str, InvoiceState]:
    """Every invoice with its open balance, its replacement and its uncredited missed trips.

    Rule 1 never looks at missed trips, so it can skip that part, which is the slow one.
    """
    missed = missed_trips(conn, copy_id) if with_missed else {}
    rows = conn.execute(
        "SELECT i.id, i.customer_id, COALESCE(b.owed, 0)::bigint, r.id FROM invoices i"
        " LEFT JOIN (SELECT invoice_id, sum(debit_cents - credit_cents) AS owed FROM ledger_lines"
        "   WHERE copy_id = %(c)s AND account = 'accounts_receivable' GROUP BY invoice_id) AS b"
        "   ON b.invoice_id = i.id"
        " LEFT JOIN invoices r ON r.copy_id = i.copy_id AND r.replaces_id = i.id"
        " WHERE i.copy_id = %(c)s",
        {"c": copy_id},
    ).fetchall()
    return {
        number: InvoiceState(customer, owed, replaced_by, tuple(missed.get(number, ())))
        for number, customer, owed, replaced_by in rows
    }


def missed_trips(conn: psycopg.Connection, copy_id: int) -> dict[str, list[MissedTrip]]:
    """Billed trips that the log now says didn't run, by invoice.

    Leaves out trips that were credited, and invoices that were cancelled. These are small steps
    on purpose: as one join, Postgres could pick a plan that takes minutes on a new copy.
    """
    trips = {
        trip_id
        for trip_id, status in conn.execute(
            "SELECT DISTINCT ON (trip_id) trip_id, status FROM trip_corrections"
            " WHERE copy_id = %s AND status IS NOT NULL ORDER BY trip_id, correction_no DESC",
            (copy_id,),
        )
        if status != "ran"
    }
    trips -= {
        row[0]
        for row in conn.execute(
            "SELECT trip_id FROM credited_trips"
            " WHERE copy_id = %s AND released_by_entry_id IS NULL",
            (copy_id,),
        )
    }
    cancelled = {
        row[0]
        for row in conn.execute(
            "SELECT e.invoice_id FROM ledger_entries r JOIN ledger_entries e"
            " ON e.copy_id = r.copy_id AND e.id = r.reverses_entry_id"
            " WHERE r.copy_id = %s AND e.kind = 'invoice'",
            (copy_id,),
        )
    }
    missed: dict[str, list[MissedTrip]] = defaultdict(list)
    for invoice_id, trip_id, cents in conn.execute(
        "SELECT invoice_id, trip_id, amount_cents FROM invoice_lines"
        " WHERE copy_id = %s AND trip_id = ANY(%s) ORDER BY trip_id",
        (copy_id, sorted(trips)),
    ):
        if invoice_id not in cancelled:
            missed[invoice_id].append(MissedTrip(trip_id, cents))
    return missed


def invoice_facts(conn: psycopg.Connection, copy_id: int, numbers: list[str]) -> dict[str, Facts]:
    """Who each invoice is for. An opening invoice has no trips, so it has no school."""
    rows = conn.execute(
        "SELECT i.id, i.customer_id, c.name, i.invoice_date, s.schools FROM invoices i"
        " JOIN customers c ON c.copy_id = i.copy_id AND c.id = i.customer_id"
        " LEFT JOIN (SELECT l.invoice_id, array_agg(DISTINCT r.school ORDER BY r.school) AS schools"
        "   FROM invoice_lines l JOIN routes r ON r.copy_id = l.copy_id AND r.id = l.route_id"
        "   WHERE l.copy_id = %(c)s AND l.invoice_id = ANY(%(n)s) GROUP BY l.invoice_id) AS s"
        "   ON s.invoice_id = i.id"
        " WHERE i.copy_id = %(c)s AND i.id = ANY(%(n)s)",
        {"c": copy_id, "n": numbers},
    ).fetchall()
    return {
        number: Facts(customer_id, customer, sent, ", ".join(schools or ()))
        for number, customer_id, customer, sent, schools in rows
    }


def payment(conn: psycopg.Connection, copy_id: int, item_id: int) -> Payment:
    row = conn.execute(
        "SELECT p.customer_id, b.amount_cents, b.note FROM payments p"
        " JOIN bank_lines b USING (copy_id, file_id, line_no)"
        " WHERE p.copy_id = %s AND p.item_id = %s",
        (copy_id, item_id),
    ).fetchone()
    if row is None:
        raise LookupError(f"Item {item_id} isn't a payment.")
    return Payment(*row, is_twin=item_id in twins(conn, copy_id))


def saved_suggestions(
    conn: psycopg.Connection, copy_id: int, item_id: int
) -> list[tuple[int, Suggestion]]:
    """The suggestions to show, each with its rule. Two or more means nothing is preselected.

    There are none once anyone has decided the item. If one no longer fits, because an invoice was
    paid since or the trip log changed, the fixed rules take a fresh look.
    """
    rows = conn.execute(
        "SELECT s.id, s.rule_no, s.reason, l.invoice_id, l.amount_cents, l.credit_cents"
        " FROM suggestions s JOIN suggestion_lines l"
        "   ON l.copy_id = s.copy_id AND l.suggestion_id = s.id"
        " JOIN items i ON i.copy_id = s.copy_id AND i.id = s.item_id"
        " WHERE s.copy_id = %s AND s.item_id = %s AND i.round = 1 ORDER BY s.id, l.invoice_id",
        (copy_id, item_id),
    ).fetchall()
    books = invoice_states(conn, copy_id) if rows else {}
    found: dict[int, tuple[int, str, list[Applied]]] = {}
    for suggestion_id, rule, reason, number, cents, credit in rows:
        invoice = books[number]
        applied = Applied(number, cents, invoice.missed if credit else ())
        if applied.credit_cents != credit or cents + credit > invoice.open_cents:
            fresh = decide(payment(conn, copy_id, item_id), books)
            return [(fresh.rule, s) for s in fresh.suggestions]
        found.setdefault(suggestion_id, (rule, reason, []))[2].append(applied)
    return [(rule, Suggestion(tuple(lines), reason)) for rule, reason, lines in found.values()]
