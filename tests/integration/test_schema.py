"""Try to break each rule the database is meant to enforce (DESIGN.md §6)."""

import psycopg
import pytest
from psycopg import errors

from tests.integration.conftest import Copy, Urls
from tieout.db.migrate import migrate


def post_cash(conn: psycopg.Connection, copy: Copy, debit: int, credit: int) -> int:
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO ledger_entries (copy_id, kind, item_id, reason)"
            " VALUES (%s, 'cash', %s, 'payment landed') RETURNING id",
            (copy.id, copy.item),
        ).fetchone()
        assert row is not None
        conn.execute(
            "INSERT INTO ledger_lines"
            " (copy_id, entry_id, line_no, account, debit_cents, credit_cents)"
            " VALUES (%(c)s, %(e)s, 1, 'cash', %(debit)s, 0),"
            " (%(c)s, %(e)s, 2, 'unapplied_cash', 0, %(credit)s)",
            {"c": copy.id, "e": row[0], "debit": debit, "credit": credit},
        )
    return row[0]


def decide(conn: psycopg.Connection, copy: Copy, by: str, round_no: int = 1) -> None:
    conn.execute(
        "INSERT INTO decisions (copy_id, item_id, round, kind, decided_by)"
        " VALUES (%s, %s, %s, 'accept', %s)",
        (copy.id, copy.item, round_no, by),
    )


def post_match(conn: psycopg.Connection, copy: Copy) -> None:
    with conn.transaction():
        conn.execute(
            "WITH e AS (INSERT INTO ledger_entries (copy_id, kind, item_id, round, reason)"
            " VALUES (%(c)s, 'match', %(i)s, 1, 'accepted') RETURNING id)"
            " INSERT INTO ledger_lines (copy_id, entry_id, line_no, account, customer_id,"
            " invoice_id, debit_cents, credit_cents)"
            " SELECT %(c)s, e.id, v.* FROM e, (VALUES"
            " (1, 'unapplied_cash', NULL, NULL, 47520, 0),"
            " (2, 'accounts_receivable', 'C1', 'INV1', 0, 47520)) AS v",
            {"c": copy.id, "i": copy.item},
        )


def ledger_size(conn: psycopg.Connection, copy: Copy) -> int:
    row = conn.execute(
        "SELECT count(*) FROM ledger_entries WHERE copy_id = %s", (copy.id,)
    ).fetchone()
    assert row is not None
    return row[0]


def test_migrating_again_changes_nothing(urls: Urls) -> None:
    assert migrate(urls.owner, urls.app, urls.eval) == []


def test_app_can_post_a_balanced_entry(app: psycopg.Connection, copy: Copy) -> None:
    post_cash(app, copy, 47520, 47520)
    assert ledger_size(app, copy) == 1


def test_i1_unbalanced_entry_is_refused(app: psycopg.Connection, copy: Copy) -> None:
    with pytest.raises(errors.RaiseException, match="does not balance: 2 lines, off by 800"):
        post_cash(app, copy, 47520, 46720)
    assert ledger_size(app, copy) == 0


def test_i1_entry_without_lines_is_refused(app: psycopg.Connection, copy: Copy) -> None:
    with pytest.raises(errors.RaiseException, match="does not balance: 0 lines"):
        app.execute(
            "INSERT INTO ledger_entries (copy_id, kind, item_id, reason)"
            " VALUES (%s, 'cash', %s, 'no lines')",
            (copy.id, copy.item),
        )


def test_posted_entry_gains_no_lines(app: psycopg.Connection, copy: Copy) -> None:
    entry = post_cash(app, copy, 47520, 47520)
    with pytest.raises(errors.RaiseException, match="ledger entry is closed"):
        app.execute(
            "INSERT INTO ledger_lines"
            " (copy_id, entry_id, line_no, account, debit_cents, credit_cents)"
            " VALUES (%(c)s, %(e)s, 3, 'cash', 50, 0), (%(c)s, %(e)s, 4, 'unapplied_cash', 0, 50)",
            {"c": copy.id, "e": entry},
        )


def add_invoice_line(conn: psycopg.Connection, copy: Copy, invoice: str) -> None:
    conn.execute(
        "INSERT INTO invoice_lines VALUES (%s, %s, 't1', 'R1', '2026-10-01', 47520)",
        (copy.id, invoice),
    )


def test_sent_invoice_never_changes(app: psycopg.Connection, copy: Copy) -> None:
    app.execute("INSERT INTO routes VALUES (%s, 'R1', 'C1', 'Elmcroft', 47520)", (copy.id,))
    app.execute("INSERT INTO trips (copy_id, id) VALUES (%s, 't1')", (copy.id,))
    with app.transaction():
        app.execute(
            "INSERT INTO invoices (copy_id, id, customer_id, invoice_date)"
            " VALUES (%s, 'INV2', 'C1', '2026-10-31')",
            (copy.id,),
        )
        add_invoice_line(app, copy, "INV2")
    with pytest.raises(errors.RaiseException, match="invoice is closed"):
        add_invoice_line(app, copy, "INV1")
    with pytest.raises(errors.RaiseException, match="never changed"):
        app.execute("UPDATE invoices SET invoice_date = '2026-01-01'")


def test_app_can_still_lock_an_invoice(app: psycopg.Connection, copy: Copy) -> None:
    query = "SELECT id FROM invoices WHERE copy_id = %s FOR UPDATE"
    assert app.execute(query, (copy.id,)).fetchall() == [("INV1",)]


def test_i3_same_bank_reference_is_refused(app: psycopg.Connection, copy: Copy) -> None:
    with pytest.raises(errors.UniqueViolation, match="bank_ref"):
        app.execute(
            "WITH i AS (INSERT INTO items (copy_id, kind) VALUES (%(c)s, 'payment') RETURNING id)"
            " INSERT INTO payments (copy_id, item_id, bank_ref, file_id, line_no)"
            " SELECT %(c)s, i.id, bank_ref, file_id, line_no FROM payments, i"
            " WHERE payments.copy_id = %(c)s",
            {"c": copy.id},
        )


def test_i5_second_decision_in_a_round_is_refused(app: psycopg.Connection, copy: Copy) -> None:
    decide(app, copy, "T1")
    with pytest.raises(errors.UniqueViolation, match="decisions_pkey"):
        decide(app, copy, "T2")


def test_i5_second_match_for_a_decision_is_refused(app: psycopg.Connection, copy: Copy) -> None:
    decide(app, copy, "T1")
    post_match(app, copy)
    with pytest.raises(errors.UniqueViolation, match="one_posting_per_decision"):
        post_match(app, copy)
    assert ledger_size(app, copy) == 1


EDITS = [
    "UPDATE ledger_entries SET reason = 'changed'",
    "UPDATE ledger_lines SET debit_cents = 1",
    "DELETE FROM ledger_entries",
    "DELETE FROM ledger_lines",
    "TRUNCATE ledger_entries CASCADE",
    "TRUNCATE ledger_lines",
]


@pytest.mark.parametrize("edit", [*EDITS, "TRUNCATE copies CASCADE"])
def test_i6_even_the_owner_cannot_change_the_ledger(
    owner: psycopg.Connection, app: psycopg.Connection, copy: Copy, edit: str
) -> None:
    post_cash(app, copy, 47520, 47520)
    with pytest.raises(errors.RaiseException, match="never changed"):
        owner.execute(edit)
    assert ledger_size(app, copy) == 1


@pytest.mark.parametrize("edit", [*EDITS, "UPDATE trips SET status = 'missed'"])
def test_i6_app_user_has_no_permission_to_edit(app: psycopg.Connection, edit: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute(edit)


def test_app_user_cannot_turn_the_lock_off(app: psycopg.Connection) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute("ALTER TABLE ledger_lines DISABLE TRIGGER ALL")


@pytest.mark.parametrize("table", ["matches", "planted_errors"])
def test_only_eval_can_read_the_answer_key(
    app: psycopg.Connection, evaluator: psycopg.Connection, table: str
) -> None:
    query = f"SELECT * FROM answer_key.{table}"  # noqa: S608 - fixed names above
    evaluator.execute(query)
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute(query)


def test_eval_user_cannot_write(evaluator: psycopg.Connection) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        evaluator.execute("INSERT INTO copies (name) VALUES ('eval')")


LEGAL = {
    ("open", "queue"),
    ("open", "posted"),
    ("queue", "posted"),
    ("posted", "reopened"),
    ("reopened", "posted"),
}
STATES = ["open", "queue", "posted", "reopened"]


@pytest.mark.parametrize("before", STATES)
@pytest.mark.parametrize("after", STATES)
def test_item_moves(app: psycopg.Connection, copy: Copy, before: str, after: str) -> None:
    if before == after:
        return
    row = app.execute(
        "INSERT INTO items (copy_id, kind, state) VALUES (%s, 'payment', %s) RETURNING id",
        (copy.id, before),
    ).fetchone()
    assert row is not None
    move = "UPDATE items SET state = %s WHERE copy_id = %s AND id = %s"
    if (before, after) in LEGAL:
        app.execute(move, (after, copy.id, row[0]))
    else:
        with pytest.raises(errors.RaiseException, match="cannot move"):
            app.execute(move, (after, copy.id, row[0]))
