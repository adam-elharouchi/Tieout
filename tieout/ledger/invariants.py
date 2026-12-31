"""Totals across a whole copy's ledger. These compare rows no single constraint can see."""

from dataclasses import dataclass

import psycopg

from tieout.money import dollars
from tieout.reports.aging import OpenInvoice


@dataclass(frozen=True)
class Totals:
    received: int
    applied: int
    unapplied: int
    receivable: int

    @property
    def off_by(self) -> int:
        """I2: cash received = cash applied + unapplied cash."""
        return self.received - self.applied - self.unapplied


def totals(conn: psycopg.Connection, copy_id: int) -> Totals:
    """applied is read from the receivable side, so it can disagree with unapplied if there's a bug.

    A reversal counts as the kind of entry it reverses.
    """
    row = conn.execute(
        "SELECT"
        " COALESCE(sum(net) FILTER (WHERE account = 'cash'), 0)::bigint,"
        " COALESCE(-sum(net) FILTER (WHERE account = 'accounts_receivable'"
        "   AND kind IN ('match', 'unapply')), 0)::bigint,"
        " COALESCE(-sum(net) FILTER (WHERE account = 'unapplied_cash'), 0)::bigint,"
        " COALESCE(sum(net) FILTER (WHERE account = 'accounts_receivable'), 0)::bigint"
        " FROM (SELECT l.account, l.debit_cents - l.credit_cents AS net,"
        "         COALESCE(o.kind, e.kind) AS kind"
        "       FROM ledger_lines l"
        "       JOIN ledger_entries e ON e.copy_id = l.copy_id AND e.id = l.entry_id"
        "       LEFT JOIN ledger_entries o"
        "         ON o.copy_id = e.copy_id AND o.id = e.reverses_entry_id"
        "       WHERE l.copy_id = %s) AS x",
        (copy_id,),
    ).fetchone()
    assert row is not None
    return Totals(*row)


def open_invoices(conn: psycopg.Connection, copy_id: int) -> list[OpenInvoice]:
    """Every invoice with a balance, for aging. Calculated from the ledger each time (§5.5)."""
    rows = conn.execute(
        "SELECT i.id, c.id, c.name, i.invoice_date, sum(l.debit_cents - l.credit_cents)::bigint"
        " FROM ledger_lines l"
        " JOIN invoices i ON i.copy_id = l.copy_id AND i.id = l.invoice_id"
        " JOIN customers c ON c.copy_id = i.copy_id AND c.id = i.customer_id"
        " WHERE l.copy_id = %s AND l.account = 'accounts_receivable'"
        " GROUP BY i.id, c.id, c.name, i.invoice_date"
        " HAVING sum(l.debit_cents - l.credit_cents) <> 0 ORDER BY i.id",
        (copy_id,),
    )
    return [OpenInvoice(*row) for row in rows]


@dataclass(frozen=True)
class Problem:
    rule: str
    entry_id: int | None
    text: str


def problems(conn: psycopg.Connection, copy_id: int) -> list[Problem]:
    """Everything wrong in a copy: I1 for each entry, I2 and I8 for the whole, and no impossible
    balances.

    When I2 is off, the entries that caused it are listed too, unless they were already reversed.
    """
    found = [
        Problem("I1", entry_id, f"entry {entry_id}: debits and credits differ by {dollars(off)}")
        for entry_id, off in conn.execute(
            "SELECT e.id, COALESCE(sum(l.debit_cents - l.credit_cents), 0)::bigint"
            " FROM ledger_entries e LEFT JOIN ledger_lines l"
            "   ON l.copy_id = e.copy_id AND l.entry_id = e.id"
            " WHERE e.copy_id = %s GROUP BY e.id"
            " HAVING count(l.line_no) < 2 OR sum(l.debit_cents - l.credit_cents) <> 0"
            " ORDER BY e.id",
            (copy_id,),
        )
    ]
    found_totals = totals(conn, copy_id)
    aged = sum(i.cents for i in open_invoices(conn, copy_id))
    if off := aged - found_totals.receivable:
        found.append(Problem("I8", None, f"OFF BY {dollars(off)}: aging vs accounts receivable"))
    if off := found_totals.off_by:
        found.append(Problem("I2", None, f"OFF BY {dollars(off)}: received vs applied + unapplied"))
        found += [
            Problem("I2", entry_id, f"entry {entry_id} ({kind}) is off by {dollars(cents)}")
            for entry_id, kind, cents in _entries_off(conn, copy_id)
        ]
    found += [
        Problem("balance", None, f"{number} was paid {dollars(-cents)} more than it owes")
        for number, cents in conn.execute(
            "SELECT invoice_id, sum(debit_cents - credit_cents)::bigint FROM ledger_lines"
            " WHERE copy_id = %s AND account = 'accounts_receivable'"
            " GROUP BY invoice_id HAVING sum(debit_cents - credit_cents) < 0 ORDER BY 1",
            (copy_id,),
        )
    ]
    return found


def _entries_off(conn: psycopg.Connection, copy_id: int) -> list[tuple[int, str, int]]:
    """Entries that don't tie by themselves, skipping any that were reversed."""
    return conn.execute(
        "SELECT * FROM (SELECT e.id, e.kind, (COALESCE(sum(l.debit_cents - l.credit_cents)"
        "     FILTER (WHERE l.account IN ('cash', 'unapplied_cash')), 0)"
        "   + COALESCE(sum(l.debit_cents - l.credit_cents) FILTER (WHERE"
        "     l.account = 'accounts_receivable' AND e.kind IN ('match', 'unapply')), 0)"
        "   )::bigint AS off"
        "   FROM ledger_entries e"
        "   JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        "   WHERE e.copy_id = %(c)s AND e.kind <> 'reversal' AND NOT EXISTS ("
        "     SELECT 1 FROM ledger_entries r"
        "     WHERE r.copy_id = e.copy_id AND r.reverses_entry_id = e.id)"
        "   GROUP BY e.id, e.kind) AS x WHERE off <> 0 ORDER BY id",
        {"c": copy_id},
    ).fetchall()
