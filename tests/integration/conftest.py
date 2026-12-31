"""A separate <name>_test database, rebuilt for every run. The development data is never touched.

Ledger rows can't be deleted, so tests don't clean up. Each one works in its own copy instead.
"""

from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tests.integration.books import create_copy
from tieout import config
from tieout.db.migrate import migrate


@dataclass(frozen=True)
class Urls:
    owner: str
    app: str
    eval: str


@dataclass(frozen=True)
class Copy:
    """One tester's copy: customer C1, a $475.20 payment item and invoice INV1."""

    id: int
    item: int


@pytest.fixture(scope="session")
def urls() -> Urls:
    owner = config.database_url()
    name = f"{conninfo_to_dict(owner)['dbname']}_test"
    with psycopg.connect(owner, autocommit=True, connect_timeout=5) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} (FORCE)").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    found = Urls(
        owner=make_conninfo(owner, dbname=name),
        app=make_conninfo(config.app_database_url(), dbname=name),
        eval=make_conninfo(config.eval_database_url(), dbname=name),
    )
    assert migrate(found.owner, found.app, found.eval) == [
        "0001_schema.sql",
        "0002_copies_and_opens.sql",
    ]
    return found


@pytest.fixture
def owner(urls: Urls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(urls.owner, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app(urls: Urls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(urls.app, autocommit=True) as conn:
        yield conn


@pytest.fixture
def evaluator(urls: Urls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(urls.eval, autocommit=True) as conn:
        yield conn


@pytest.fixture
def copy(app: psycopg.Connection) -> Copy:
    def insert(query: str, *values: object) -> int:
        row = app.execute(query, values).fetchone()
        assert row is not None
        return row[0]

    c = create_copy(app)
    with app.transaction():
        app.execute("INSERT INTO customers VALUES (%s, 'C1', 'Granite Valley', 'North')", (c,))
        app.execute(
            "INSERT INTO invoices (copy_id, id, customer_id, invoice_date)"
            " VALUES (%s, 'INV1', 'C1', '2026-10-31')",
            (c,),
        )
        file_id = insert(
            "INSERT INTO bank_files (copy_id, content_sha256, expected_lines)"
            " VALUES (%s, 'abc', 1) RETURNING id",
            c,
        )
        app.execute(
            "INSERT INTO bank_lines VALUES"
            " (%s, %s, 1, 'REF1', 'Granite Valley', '2026-11-05', 47520, '', 'loaded')",
            (c, file_id),
        )
        item = insert("INSERT INTO items (copy_id, kind) VALUES (%s, 'payment') RETURNING id", c)
        app.execute(
            "INSERT INTO payments (copy_id, item_id, bank_ref, file_id, line_no, customer_id)"
            " VALUES (%s, %s, 'REF1', %s, 1, 'C1')",
            (c, item, file_id),
        )
    return Copy(c, item)
