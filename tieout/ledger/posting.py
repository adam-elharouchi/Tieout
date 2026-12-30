"""Write entries to the ledger. Everything goes through _post, inside the caller's transaction."""

from collections.abc import Collection, Mapping
from datetime import date

import psycopg
from psycopg.pq import TransactionStatus

from tieout.billing import Invoice
from tieout.ledger import accounts
from tieout.ledger.accounts import Account, Entry, Line
from tieout.ledger.invariants import totals
from tieout.money import dollars


class PostingRefused(Exception):
    """The posting would break a rule, so nothing was written."""


class LedgerOff(PostingRefused):
    """Received doesn't equal applied plus unapplied, so nothing posts in this copy (§10)."""


def post_invoice(
    conn: psycopg.Connection, copy_id: int, invoice: Invoice, replaces: str | None = None
) -> int:
    """Save an invoice with its lines, and post it."""
    _save_invoice(conn, copy_id, invoice.id, invoice.customer_id, invoice.invoice_date, replaces)
    columns = "(copy_id, invoice_id, trip_id, route_id, service_date, amount_cents)"
    with conn.cursor() as cur, cur.copy("COPY invoice_lines " + columns + " FROM STDIN") as copy:
        for x in invoice.lines:
            row = (copy_id, invoice.id, x.trip_id, x.route_id, x.service_date, x.amount_cents)
            copy.write_row(row)
    entry = accounts.invoice_sent(invoice.id, invoice.customer_id, invoice.amount_cents)
    return _post(conn, copy_id, entry)


def post_opening_invoice(
    conn: psycopg.Connection, copy_id: int, number: str, customer_id: str, sent: date, cents: int
) -> int:
    """An older invoice that was still open when the month began. Its trips aren't in the log."""
    _save_invoice(conn, copy_id, number, customer_id, sent)
    return _post(conn, copy_id, accounts.invoice_sent(number, customer_id, cents))


def _save_invoice(
    conn: psycopg.Connection,
    copy_id: int,
    number: str,
    customer_id: str,
    sent: date,
    replaces: str | None = None,
) -> None:
    _require_transaction(conn)
    conn.execute(
        "INSERT INTO invoices (copy_id, id, customer_id, invoice_date, replaces_id)"
        " VALUES (%s, %s, %s, %s, %s)",
        (copy_id, number, customer_id, sent, replaces),
    )


def post_cash(conn: psycopg.Connection, copy_id: int, item_id: int) -> int:
    """The amount comes from the bank line, so it can't differ from what the bank sent."""
    row = conn.execute(
        "SELECT p.customer_id, b.amount_cents FROM payments p"
        " JOIN bank_lines b USING (copy_id, file_id, line_no)"
        " WHERE p.copy_id = %s AND p.item_id = %s",
        (copy_id, item_id),
    ).fetchone()
    if row is None:
        raise PostingRefused(f"Item {item_id} isn't a payment.")
    return _post(conn, copy_id, accounts.cash_landed(item_id, *row))


def post_match(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    applied: Mapping[str, int],
    reason: str,
) -> int:
    """Apply a payment. applied maps each invoice to cents."""
    row = conn.execute(
        "SELECT customer_id FROM payments WHERE copy_id = %s AND item_id = %s", (copy_id, item_id)
    ).fetchone()
    if row is None:
        raise PostingRefused(f"Item {item_id} isn't a payment.")
    if not applied:
        raise PostingRefused("A match needs at least one invoice.")
    by_customer = {(_customer(conn, copy_id, i), i): cents for i, cents in applied.items()}
    entry = accounts.match_approved(item_id, round_no, row[0], by_customer, reason)
    return _post(conn, copy_id, entry)


def post_credit(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    invoice_id: str,
    trip_ids: Collection[str],
    reason: str,
) -> int:
    """Credit missed trips at the price they were billed. No trip is credited twice."""
    wanted = sorted(set(trip_ids))
    row = conn.execute(
        "SELECT count(*), COALESCE(sum(amount_cents), 0)::bigint FROM invoice_lines"
        " WHERE copy_id = %s AND invoice_id = %s AND trip_id = ANY(%s)",
        (copy_id, invoice_id, wanted),
    ).fetchone()
    assert row is not None
    if not wanted or row[0] != len(wanted):
        raise PostingRefused(f"Only trips billed on {invoice_id} can be credited to it.")
    customer = _customer(conn, copy_id, invoice_id)
    entry_id = _post(
        conn,
        copy_id,
        accounts.credit_memo(item_id, round_no, customer, invoice_id, row[1], reason),
    )
    conn.execute(
        "INSERT INTO credited_trips (copy_id, entry_id, invoice_id, trip_id)"
        " SELECT %s, %s, %s, unnest(%s::text[])",
        (copy_id, entry_id, invoice_id, wanted),
    )
    return entry_id


def post_unapply(
    conn: psycopg.Connection,
    copy_id: int,
    item_id: int,
    round_no: int,
    invoice_id: str,
    cents: int,
    reason: str,
) -> int:
    """Take cash off a paid invoice, so a credit fits. The customer keeps it as unapplied cash."""
    customer = _customer(conn, copy_id, invoice_id)
    entry = accounts.cash_unapplied(item_id, round_no, customer, invoice_id, cents, reason)
    return _post(conn, copy_id, entry)


def reverse(
    conn: psycopg.Connection,
    copy_id: int,
    entry_id: int,
    reason: str,
    round_no: int | None = None,
    decided_item: int | None = None,
    repair: bool = False,
) -> int:
    """Cancel an entry with an opposite one. The original stays as it is.

    decided_item is the item behind the decision, when the entry itself has none.
    repair is for the fix command only: it may post while the totals don't tie (§10).
    """
    head = conn.execute(
        "SELECT kind, reason, invoice_id, item_id, round, reverses_entry_id FROM ledger_entries"
        " WHERE copy_id = %s AND id = %s",
        (copy_id, entry_id),
    ).fetchone()
    if head is None:
        raise PostingRefused(f"There's no entry {entry_id}.")
    lines = conn.execute(
        "SELECT account, debit_cents, credit_cents, customer_id, invoice_id FROM ledger_lines"
        " WHERE copy_id = %s AND entry_id = %s ORDER BY line_no",
        (copy_id, entry_id),
    ).fetchall()
    kind, old_reason, invoice_id, item_id, old_round, reverses = head
    original = Entry(
        kind,
        old_reason,
        tuple(Line(Account(account), *rest) for account, *rest in lines),
        invoice_id,
        item_id or decided_item,
        old_round,
        reverses,
    )
    if kind == "reversal":
        raise PostingRefused("A reversal can't be reversed. Post the right entry instead.")
    entry = accounts.reversal(original, entry_id, reason, round_no)
    new_id = _post(conn, copy_id, entry, repair)
    conn.execute(
        "UPDATE credited_trips SET released_by_entry_id = %s WHERE copy_id = %s AND entry_id = %s",
        (new_id, copy_id, entry_id),
    )
    return new_id


def open_balance(conn: psycopg.Connection, copy_id: int, invoice_id: str) -> int:
    """What the invoice still owes, added up from the ledger every time (§5.5)."""
    row = conn.execute(
        "SELECT COALESCE(sum(debit_cents - credit_cents), 0)::bigint FROM ledger_lines"
        " WHERE copy_id = %s AND invoice_id = %s AND account = 'accounts_receivable'",
        (copy_id, invoice_id),
    ).fetchone()
    assert row is not None
    return row[0]


def cash_applied(conn: psycopg.Connection, copy_id: int, invoice_id: str) -> int:
    """How much cash, not credit, sits on the invoice."""
    row = conn.execute(
        "SELECT COALESCE(sum(l.credit_cents - l.debit_cents), 0)::bigint FROM ledger_lines l"
        " JOIN ledger_entries e ON e.copy_id = l.copy_id AND e.id = l.entry_id"
        " LEFT JOIN ledger_entries o ON o.copy_id = e.copy_id AND o.id = e.reverses_entry_id"
        " WHERE l.copy_id = %s AND l.invoice_id = %s AND l.account = 'accounts_receivable'"
        " AND COALESCE(o.kind, e.kind) IN ('match', 'unapply')",
        (copy_id, invoice_id),
    ).fetchone()
    assert row is not None
    return row[0]


def unapplied_on(conn: psycopg.Connection, copy_id: int, item_id: int) -> int:
    """How much of an item's cash isn't applied to an invoice."""
    row = conn.execute(
        "SELECT COALESCE(sum(l.credit_cents - l.debit_cents), 0)::bigint FROM ledger_lines l"
        " JOIN ledger_entries e ON e.copy_id = l.copy_id AND e.id = l.entry_id"
        " WHERE l.copy_id = %s AND e.item_id = %s AND l.account = 'unapplied_cash'",
        (copy_id, item_id),
    ).fetchone()
    assert row is not None
    return row[0]


def _customer(conn: psycopg.Connection, copy_id: int, invoice_id: str) -> str:
    row = conn.execute(
        "SELECT customer_id FROM invoices WHERE copy_id = %s AND id = %s", (copy_id, invoice_id)
    ).fetchone()
    if row is None:
        raise PostingRefused(f"There's no invoice {invoice_id}.")
    return row[0]


def _require_transaction(conn: psycopg.Connection) -> None:
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("Posting needs an open transaction, so it's all saved or none of it is.")


def _require_owner(conn: psycopg.Connection) -> None:
    row = conn.execute(
        "SELECT tableowner = current_user FROM pg_tables"
        " WHERE schemaname = 'public' AND tablename = 'ledger_entries'"
    ).fetchone()
    if row != (True,):
        raise LedgerOff("Only the owner login can post while the totals don't tie.")


def _post(conn: psycopg.Connection, copy_id: int, entry: Entry, repair: bool = False) -> int:
    """Lock what the entry touches, write it, then refuse it if any balance went below zero.

    Refusing raises, so the caller's transaction undoes the entry. The item is locked before the
    invoices, and invoices in ID order, so two postings can't wait for each other forever.
    The invoice lock still lets other payments save a suggestion that names the invoice.
    """
    _require_transaction(conn)
    if repair:
        _require_owner(conn)
    elif off := totals(conn, copy_id).off_by:
        raise LedgerOff(f"The totals are off by {dollars(off)}, so nothing can post.")
    if entry.item_id is not None:
        conn.execute(
            "SELECT 1 FROM items WHERE copy_id = %s AND id = %s FOR UPDATE",
            (copy_id, entry.item_id),
        )
    invoices = sorted({x.invoice_id for x in entry.lines if x.invoice_id})
    for invoice_id in invoices:
        conn.execute(
            "SELECT 1 FROM invoices WHERE copy_id = %s AND id = %s FOR NO KEY UPDATE",
            (copy_id, invoice_id),
        )
    if entry.reverses_entry_id is not None:
        done = conn.execute(
            "SELECT id FROM ledger_entries WHERE copy_id = %s AND reverses_entry_id = %s",
            (copy_id, entry.reverses_entry_id),
        ).fetchone()
        if done:
            raise PostingRefused(f"Entry {entry.reverses_entry_id} was already reversed.")

    row = conn.execute(
        "INSERT INTO ledger_entries"
        " (copy_id, kind, invoice_id, item_id, round, reverses_entry_id, reason)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            copy_id,
            entry.kind,
            entry.invoice_id,
            entry.item_id,
            entry.round,
            entry.reverses_entry_id,
            entry.reason,
        ),
    ).fetchone()
    assert row is not None
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ledger_lines (copy_id, entry_id, line_no, account, customer_id,"
            " invoice_id, debit_cents, credit_cents) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    copy_id,
                    row[0],
                    n,
                    x.account,
                    x.customer_id,
                    x.invoice_id,
                    x.debit_cents,
                    x.credit_cents,
                )
                for n, x in enumerate(entry.lines, start=1)
            ],
        )

    for invoice_id in invoices:
        if open_balance(conn, copy_id, invoice_id) < 0:
            raise PostingRefused(f"{invoice_id} would be paid more than it owes.")
        if cash_applied(conn, copy_id, invoice_id) < 0:
            raise PostingRefused(f"{invoice_id} doesn't have that much cash on it.")
    if entry.item_id is not None and unapplied_on(conn, copy_id, entry.item_id) < 0:
        raise PostingRefused("That's more than the payment has left.")
    return row[0]
