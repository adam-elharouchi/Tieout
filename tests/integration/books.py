"""Make customers, invoices, payments and decisions for ledger tests."""

from datetime import date, timedelta
from uuid import uuid4

import psycopg

from tieout.billing import Invoice, InvoiceLine
from tieout.ledger.posting import post_cash, post_invoice


def new_copy(conn: psycopg.Connection, customers: tuple[str, ...] = ("C1", "C2")) -> int:
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO copies (name) VALUES (%s) RETURNING id", (uuid4().hex,)
        ).fetchone()
        assert row is not None
        for c in customers:
            conn.execute("INSERT INTO customers VALUES (%s, %s, %s, 'North')", (row[0], c, c))
            conn.execute(
                "INSERT INTO routes VALUES (%s, %s, %s, 'Mill', 100)", (row[0], f"R-{c}", c)
            )
    return row[0]


def send_invoice(
    conn: psycopg.Connection, copy_id: int, invoice_id: str, customer: str, *trips: int
) -> int:
    """One trip for each amount, named INV-1, INV-2 and so on. Returns the ledger entry."""
    lines = tuple(
        InvoiceLine(f"{invoice_id}-{n}", f"R-{customer}", date(2026, 10, 1) + timedelta(n), cents)
        for n, cents in enumerate(trips, start=1)
    )
    with conn.transaction():
        for x in lines:
            conn.execute(
                "INSERT INTO trips VALUES (%s, %s, %s, 'B1', %s, 'ran')",
                (copy_id, x.trip_id, x.route_id, x.service_date),
            )
        invoice = Invoice(invoice_id, customer, date(2026, 10, 31), lines)
        return post_invoice(conn, copy_id, invoice)


def new_item(conn: psycopg.Connection, copy_id: int, kind: str) -> int:
    row = conn.execute(
        "INSERT INTO items (copy_id, kind) VALUES (%s, %s) RETURNING id", (copy_id, kind)
    ).fetchone()
    assert row is not None
    return row[0]


def land_payment(conn: psycopg.Connection, copy_id: int, customer: str | None, cents: int) -> int:
    """Returns the payment's item."""
    ref = uuid4().hex
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO bank_files (copy_id, content_sha256, expected_lines)"
            " VALUES (%s, %s, 1) RETURNING id",
            (copy_id, ref),
        ).fetchone()
        assert row is not None
        conn.execute(
            "INSERT INTO bank_lines VALUES (%s, %s, 1, %s, '', '2026-11-10', %s, '', 'loaded')",
            (copy_id, row[0], ref, cents),
        )
        item = new_item(conn, copy_id, "payment")
        conn.execute(
            "INSERT INTO payments (copy_id, item_id, bank_ref, file_id, line_no, customer_id)"
            " VALUES (%s, %s, %s, %s, 1, %s)",
            (copy_id, item, ref, row[0], customer),
        )
        post_cash(conn, copy_id, item)
    return item


def decide(conn: psycopg.Connection, copy_id: int, item: int, kind: str = "accept") -> int:
    """Returns the round."""
    row = conn.execute(
        "INSERT INTO decisions (copy_id, item_id, round, kind, decided_by)"
        " SELECT %(c)s, %(i)s, count(*) + 1, %(k)s, 'clerk' FROM decisions"
        " WHERE copy_id = %(c)s AND item_id = %(i)s RETURNING round",
        {"c": copy_id, "i": item, "k": kind},
    ).fetchone()
    assert row is not None
    return row[0]
