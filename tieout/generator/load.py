"""Save a month as a new copy: its customers, routes, trips and locked answer key."""

from collections.abc import Iterable

import psycopg
from psycopg import sql

from tieout.generator.month import Month


def load(owner_url: str, month: Month, label: str) -> str:
    """Return the new copy's name. Ledger rows can't be deleted, so every run gets its own copy."""
    with psycopg.connect(owner_url, connect_timeout=5) as conn:
        conn.execute("LOCK TABLE copies IN SHARE ROW EXCLUSIVE MODE")
        row = conn.execute(
            "SELECT count(*) + 1 FROM copies WHERE starts_with(name, %s)", (f"{label} #",)
        ).fetchone()
        assert row is not None
        name = f"{label} #{row[0]}"
        row = conn.execute("INSERT INTO copies (name) VALUES (%s) RETURNING id", (name,)).fetchone()
        assert row is not None
        copy_id = row[0]

        def save(table: str, columns: str, rows: Iterable[tuple[object, ...]]) -> None:
            query = sql.SQL("COPY {} ({}) FROM STDIN").format(
                sql.Identifier(*table.split(".")),
                sql.SQL(", ").join(map(sql.Identifier, ["copy_id", *columns.split()])),
            )
            with conn.cursor() as cur, cur.copy(query) as copy:
                for values in rows:
                    copy.write_row((copy_id, *values))

        save("customers", "id name company", ((c.id, c.name, c.company) for c in month.customers))
        save(
            "customer_names",
            "payer_name customer_id",
            ((n, c.id) for c in month.customers for n in (c.name, c.bank_name)),
        )
        save(
            "routes",
            "id customer_id school daily_rate_cents",
            ((r.id, r.customer_id, r.school, r.daily_rate_cents) for r in month.routes),
        )
        save(
            "trips",
            "id route_id bus_id service_date status",
            ((t.id, t.route_id, t.bus_id, t.service_date, t.status) for t in month.trips),
        )
        save(
            "answer_key.matches",
            "bank_ref invoice_id amount_cents",
            ((m.bank_ref, m.invoice_id, m.amount_cents) for m in month.matches),
        )
        save(
            "answer_key.planted_errors",
            "error_kind subject_id",
            ((e.kind, e.subject_id) for e in month.planted_errors),
        )
    return name
