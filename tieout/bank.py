"""Load a bank file one payment at a time (DESIGN.md §4.1, §4.2, §7.2, ADR-0001)."""

import csv
import hashlib
import io
from collections import Counter
from dataclasses import dataclass
from datetime import date

import psycopg

from tieout.ledger.posting import post_cash

COLUMNS = ["bank_ref", "payer_name", "paid_on", "amount_cents", "note"]


class BadFile(ValueError):
    """The file can't be read, so nothing from it was saved."""


@dataclass(frozen=True)
class BankLine:
    bank_ref: str
    payer_name: str
    paid_on: date
    amount_cents: int
    note: str


@dataclass(frozen=True)
class Loaded:
    """What one load did. already counts lines that an earlier load of this same file saved."""

    lines: int
    loaded: int = 0
    repeat: int = 0
    held: int = 0
    already: int = 0


@dataclass(frozen=True)
class Partial:
    file_id: int
    done: int
    expected: int


def parse(content: bytes) -> list[BankLine]:
    """Read the whole file before anything is saved. One unreadable line refuses all of it."""
    try:
        rows = csv.DictReader(io.StringIO(content.decode("utf-8"), newline=""), strict=True)
        if rows.fieldnames != COLUMNS:
            raise BadFile(f"The columns should be {', '.join(COLUMNS)}.")
        return [_line(n, row) for n, row in enumerate(rows, start=1)]
    except (UnicodeDecodeError, csv.Error) as e:
        raise BadFile(f"The file can't be read: {e}.") from e


def _line(n: int, row: dict[str, str]) -> BankLine:
    if None in row or None in row.values():
        raise BadFile(f"Payment {n} has the wrong number of columns.")
    if not row["bank_ref"].strip():
        raise BadFile(f"Payment {n} has no bank reference.")
    amount = row["amount_cents"]
    if not (amount.isascii() and amount.isdigit() and int(amount) > 0):
        raise BadFile(f"Payment {n} has the amount '{amount}', not a positive number of cents.")
    try:
        paid_on = date.fromisoformat(row["paid_on"])
    except ValueError as e:
        raise BadFile(f"Payment {n} has the date '{row['paid_on']}'.") from e
    return BankLine(row["bank_ref"], row["payer_name"], paid_on, int(amount), row["note"])


def load_bank_file(conn: psycopg.Connection, copy_id: int, content: bytes) -> Loaded:
    """Load a file, or pick up where an earlier load of the same file stopped.

    The expected count is saved first, and then each line in its own transaction. The connection
    must be in autocommit mode, or all of them would be one transaction.
    """
    if not conn.autocommit:
        raise RuntimeError("Loading a bank file needs an autocommit connection.")
    lines = parse(content)
    if not lines:
        raise BadFile("The file has no payments.")
    digest = hashlib.sha256(content).hexdigest()
    conn.execute(
        "INSERT INTO bank_files (copy_id, content_sha256, expected_lines) VALUES (%s, %s, %s)"
        " ON CONFLICT (copy_id, content_sha256) DO NOTHING",
        (copy_id, digest, len(lines)),
    )
    row = conn.execute(
        "SELECT id FROM bank_files WHERE copy_id = %s AND content_sha256 = %s", (copy_id, digest)
    ).fetchone()
    assert row is not None
    outcomes = Counter(
        _load_line(conn, copy_id, row[0], n, line) for n, line in enumerate(lines, start=1)
    )
    return Loaded(len(lines), **outcomes)


def _load_line(
    conn: psycopg.Connection, copy_id: int, file_id: int, line_no: int, line: BankLine
) -> str:
    with conn.transaction():
        # One line at a time in each copy, even if two people load files at once.
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('bank ' || %s, 0))", (copy_id,))
        if conn.execute(
            "SELECT 1 FROM bank_lines WHERE copy_id = %s AND file_id = %s AND line_no = %s",
            (copy_id, file_id, line_no),
        ).fetchone():
            return "already"

        first = conn.execute(
            "SELECT b.payer_name, b.paid_on, b.amount_cents FROM payments p"
            " JOIN bank_lines b USING (copy_id, file_id, line_no)"
            " WHERE p.copy_id = %s AND p.bank_ref = %s",
            (copy_id, line.bank_ref),
        ).fetchone()
        if first is None:
            outcome = "loaded"
        elif first == (line.payer_name, line.paid_on, line.amount_cents):
            outcome = "repeat"
        else:
            outcome = "held"
        conn.execute(
            "INSERT INTO bank_lines (copy_id, file_id, line_no, bank_ref, payer_name, paid_on,"
            " amount_cents, note, outcome) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                copy_id,
                file_id,
                line_no,
                line.bank_ref,
                line.payer_name,
                line.paid_on,
                line.amount_cents,
                line.note,
                outcome,
            ),
        )
        if outcome == "loaded":
            _add_payment(conn, copy_id, file_id, line_no, line)
        return outcome


def _add_payment(
    conn: psycopg.Connection, copy_id: int, file_id: int, line_no: int, line: BankLine
) -> None:
    known = conn.execute(
        "SELECT customer_id FROM customer_names WHERE copy_id = %s AND payer_name = %s",
        (copy_id, line.payer_name),
    ).fetchone()
    item = conn.execute(
        "INSERT INTO items (copy_id, kind) VALUES (%s, 'payment') RETURNING id", (copy_id,)
    ).fetchone()
    assert item is not None
    conn.execute(
        "INSERT INTO payments (copy_id, item_id, bank_ref, file_id, line_no, customer_id)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (copy_id, item[0], line.bank_ref, file_id, line_no, known[0] if known else None),
    )
    post_cash(conn, copy_id, item[0])


def twins(conn: psycopg.Connection, copy_id: int) -> set[int]:
    """Unposted payments with the same customer, date and amount as another payment.

    Worked out from the payments each time, so a twin that arrives later also flags the first one,
    unless that one is already posted. Unknown payers are compared by name.
    """
    rows = conn.execute(
        "WITH p AS (SELECT p.item_id, b.paid_on, b.amount_cents,"
        "             COALESCE('id ' || p.customer_id, 'name ' || b.payer_name) AS payer"
        "           FROM payments p JOIN bank_lines b USING (copy_id, file_id, line_no)"
        "           WHERE p.copy_id = %(c)s)"
        " SELECT p.item_id FROM p JOIN items i ON i.copy_id = %(c)s AND i.id = p.item_id"
        " WHERE i.state <> 'posted' AND EXISTS (SELECT 1 FROM p AS other"
        "   WHERE other.item_id <> p.item_id AND other.payer = p.payer"
        "   AND other.paid_on = p.paid_on AND other.amount_cents = p.amount_cents)",
        {"c": copy_id},
    ).fetchall()
    return {row[0] for row in rows}


def partial_files(conn: psycopg.Connection, copy_id: int) -> list[Partial]:
    """Files that stopped partway. Nothing from them may post yet."""
    rows = conn.execute(
        "SELECT f.id, count(l.line_no), f.expected_lines FROM bank_files f"
        " LEFT JOIN bank_lines l ON l.copy_id = f.copy_id AND l.file_id = f.id"
        " WHERE f.copy_id = %s GROUP BY f.id, f.expected_lines"
        " HAVING count(l.line_no) < f.expected_lines ORDER BY f.id",
        (copy_id,),
    ).fetchall()
    return [Partial(*row) for row in rows]
