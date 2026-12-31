"""What the aging, scorecard and ledger pages show (DESIGN.md §5, §8.3 to §8.5). Reads only."""

from dataclasses import dataclass
from datetime import datetime

import psycopg

from tieout.ledger.accounts import Account
from tieout.reports.scorecard import Compared, percent
from tieout.review import AUTO

Conn = psycopg.Connection
PAGE = 25
ACCOUNTS = {
    Account.CASH: "Cash",
    Account.ACCOUNTS_RECEIVABLE: "Accounts Receivable",
    Account.UNAPPLIED_CASH: "Unapplied Cash",
    Account.ROUTE_REVENUE: "Route Revenue",
    Account.BILLING_CREDITS: "Billing Credits",
}
KINDS = {
    "invoice": "Invoice sent",
    "cash": "Payment landed",
    "match": "Payment applied",
    "credit": "Credit memo",
    "unapply": "Payment unapplied",
    "reversal": "Reversal",
}


@dataclass(frozen=True)
class Live:
    """Tieout's own numbers, counted from this copy's decisions and ledger."""

    payments: int
    exceptions: int
    postings: int
    reversed: int
    invoices: int
    corrected: int


def live(conn: Conn, copy_id: int) -> Live:
    row = conn.execute(
        "SELECT"
        " (SELECT count(*) FROM payments WHERE copy_id = %(c)s),"
        " (SELECT count(*) FROM payments p WHERE copy_id = %(c)s AND NOT EXISTS ("
        "   SELECT 1 FROM decisions d WHERE d.copy_id = p.copy_id AND d.item_id = p.item_id"
        "   AND d.decided_by = %(auto)s)),"
        # A payment and its credit are approved together, so they count as one posting.
        " count(DISTINCT (e.item_id, e.round)),"
        " count(DISTINCT (e.item_id, e.round)) FILTER (WHERE r.id IS NOT NULL)"
        " FROM ledger_entries e LEFT JOIN ledger_entries r"
        "   ON r.copy_id = e.copy_id AND r.reverses_entry_id = e.id"
        " WHERE e.copy_id = %(c)s AND e.kind IN ('match', 'credit', 'unapply')",
        {"c": copy_id, "auto": AUTO},
    ).fetchone()
    assert row is not None
    # This month's invoices are the ones with trips. A replacement isn't counted as another one.
    sent = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE"
        "   EXISTS (SELECT 1 FROM invoices n WHERE n.copy_id = i.copy_id AND n.replaces_id = i.id)"
        "   OR EXISTS (SELECT 1 FROM credited_trips t WHERE t.copy_id = i.copy_id"
        "     AND t.invoice_id = i.id AND t.released_by_entry_id IS NULL))"
        " FROM invoices i WHERE i.copy_id = %(c)s AND i.replaces_id IS NULL AND EXISTS ("
        "   SELECT 1 FROM invoice_lines l WHERE l.copy_id = i.copy_id AND l.invoice_id = i.id)",
        {"c": copy_id},
    ).fetchone()
    assert sent is not None
    return Live(*row, *sent)


@dataclass(frozen=True)
class Cell:
    figure: str
    of: str = ""


@dataclass(frozen=True)
class Measure:
    name: str
    about: str
    cells: tuple[Cell, ...]


def _share(part: int, whole: int, places: int = 0) -> Cell:
    return Cell(percent(part, whole, places), f"{part:,} of {whole:,}")


def measures(now: Live, saved: Compared | None) -> tuple[tuple[str, ...], list[Measure]]:
    """The columns and rows. Without a saved comparison, only Tieout's own column is known."""
    exceptions = _share(now.exceptions, now.payments)
    rework = _share(now.reversed, now.postings)
    made = _share(now.corrected, now.invoices)
    if saved is None:
        base: tuple = ()
    else:
        base = (saved.nothing, saved.basic)

    def row(name: str, about: str, *cells: Cell) -> Measure:
        return Measure(name, about, cells)

    rows = [
        row(
            "Exceptions",
            "Payments that need a person",
            *(_share(b.exceptions, b.payments) for b in base),
            exceptions,
        )
    ]
    if saved:
        every = (*base, saved.tieout)
        rows.append(
            row(
                "Wrong automatic postings",
                "Checked against the month's answer key",
                *(Cell(str(r.wrong), f"of {r.posted} posted") for r in every),
            )
        )
    rows.append(
        row("Rework", "Postings reversed so far", *(_share(0, b.posted) for b in base), rework)
    )
    if saved:
        rows += [
            row(
                "Bad trips billed",
                "Arrived with a problem and went onto an invoice unfixed",
                *(Cell(str(r.bad_trips_billed), "trips") for r in every),
            ),
            row(
                "Invoices that need a correction",
                "Billed a trip that didn't run, or billed one twice",
                *(_share(r.need_correction, r.invoices) for r in every),
            ),
        ]
    rows.append(
        row(
            "Corrections made",
            "Invoices credited or reissued so far",
            *(_share(0, b.invoices) for b in base),
            made,
        )
    )
    if saved:
        complete = _share(saved.complete_trips, saved.trips, 1)
        cycle = Cell(f"{saved.days_to_pay / saved.paid:.1f}", "days")
        rows += [
            row("Data completeness", "Trips that arrived with no problem", *[complete] * 3),
            row("Cycle time", "Average days from invoice to payment", *[cycle] * 3),
        ]
    return (("Nothing", "Basic matching") if saved else ()) + ("Tieout",), rows


@dataclass(frozen=True)
class Balance:
    account: str
    debit: int
    credit: int


def balances(conn: Conn, copy_id: int) -> list[Balance]:
    """One balance for each account, on its debit or credit side."""
    net = dict(
        conn.execute(
            "SELECT account, sum(debit_cents - credit_cents)::bigint FROM ledger_lines"
            " WHERE copy_id = %s GROUP BY account",
            (copy_id,),
        ).fetchall()
    )
    return [
        Balance(name, max(net.get(a, 0), 0), max(-net.get(a, 0), 0)) for a, name in ACCOUNTS.items()
    ]


@dataclass(frozen=True)
class EntryLine:
    account: str
    who: str
    invoice: str
    debit: int
    credit: int


@dataclass(frozen=True)
class EntryRow:
    id: int
    kind: str
    reason: str
    at: datetime
    reverses: int | None
    item_id: int | None
    lines: tuple[EntryLine, ...]


def entries(conn: Conn, copy_id: int, before: int | None) -> tuple[list[EntryRow], int | None]:
    """Newest first. Also returns where the next page starts, if there is one."""
    heads = conn.execute(
        "SELECT id, kind, reason, posted_at, reverses_entry_id, item_id FROM ledger_entries"
        " WHERE copy_id = %(c)s AND (%(b)s::bigint IS NULL OR id < %(b)s)"
        " ORDER BY id DESC LIMIT %(n)s",
        {"c": copy_id, "b": before, "n": PAGE + 1},
    ).fetchall()
    shown = heads[:PAGE]
    lines: dict[int, list[EntryLine]] = {head[0]: [] for head in shown}
    for entry, account, name, invoice, debit, credit in conn.execute(
        "SELECT l.entry_id, l.account, c.name, l.invoice_id, l.debit_cents, l.credit_cents"
        " FROM ledger_lines l LEFT JOIN customers c"
        "   ON c.copy_id = l.copy_id AND c.id = l.customer_id"
        " WHERE l.copy_id = %s AND l.entry_id = ANY(%s) ORDER BY l.entry_id, l.line_no",
        (copy_id, list(lines)),
    ):
        lines[entry].append(EntryLine(ACCOUNTS[account], name or "", invoice or "", debit, credit))
    rows = [
        EntryRow(i, KINDS[kind], reason, at, reverses, item, tuple(lines[i]))
        for i, kind, reason, at, reverses, item in shown
    ]
    return rows, (shown[-1][0] if len(heads) > PAGE else None)
