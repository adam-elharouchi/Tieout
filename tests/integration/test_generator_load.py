from datetime import date

import psycopg
import pytest
from psycopg import errors

from tests.integration.conftest import Urls
from tieout.generator.load import load
from tieout.generator.month import generate


def test_each_run_gets_its_own_copy_and_a_locked_key(
    urls: Urls, app: psycopg.Connection, evaluator: psycopg.Connection
) -> None:
    month = generate(7, date(2026, 10, 1))
    assert load(urls.owner, month, "load-test") == "load-test #1"
    assert load(urls.owner, month, "load-test") == "load-test #2"
    count = (
        "SELECT count(*) FROM trips JOIN copies ON copies.id = copy_id WHERE name = 'load-test #2'"
    )
    assert app.execute(count).fetchone() == (len(month.trips),)
    key = "SELECT bank_ref, invoice_id, amount_cents FROM answer_key.matches"
    assert len(evaluator.execute(key).fetchall()) == 2 * len(month.matches)
    with pytest.raises(errors.InsufficientPrivilege):
        app.execute(key)
