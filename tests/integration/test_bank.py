"""Bank file load (DESIGN.md §4.1, §4.2, §7.2) against real Postgres."""

from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from tests.integration.books import decide, new_copy, send_invoice
from tests.integration.conftest import Urls
from tieout import bank
from tieout.bank import BadFile, Loaded, Partial, load_bank_file, partial_files, twins
from tieout.ledger.invariants import Totals, totals
from tieout.ledger.posting import post_match

Conn = psycopg.Connection


def bank_file(*rows: tuple[str, str, str, int]) -> bytes:
    lines = [",".join(map(str, row)) + ",note" for row in rows]
    return "\n".join([",".join(bank.COLUMNS), *lines, ""]).encode()


def fifty(start: int = 1, end: int = 50) -> list[tuple[str, str, str, int]]:
    return [(f"BK{n}", "Mill Schools", "2026-11-02", 100 * n) for n in range(start, end + 1)]


@pytest.fixture
def c(app: Conn) -> int:
    copy_id = new_copy(app)
    names = "INSERT INTO customer_names VALUES (%s, %s, %s)"
    app.execute(names, (copy_id, "Mill Schools", "C1"))
    app.execute(names, (copy_id, "MILL SCH", "C1"))
    app.execute(names, (copy_id, "Elm Schools", "C2"))
    return copy_id


def snapshot(conn: Conn, c: int) -> list[object]:
    count = "SELECT (SELECT count(*) FROM {t} WHERE copy_id = %s)"
    tables = ("bank_files", "bank_lines", "items", "payments", "ledger_entries", "ledger_lines")
    return [conn.execute(count.replace("{t}", t), (c,)).fetchone() for t in tables]


def item(conn: Conn, c: int, ref: str) -> int:
    row = conn.execute(
        "SELECT item_id FROM payments WHERE copy_id = %s AND bank_ref = %s", (c, ref)
    ).fetchone()
    assert row is not None
    return row[0]


def test_i3_same_file_twice_changes_nothing(app: Conn, c: int) -> None:
    content = bank_file(*fifty())
    assert load_bank_file(app, c, content) == Loaded(50, loaded=50)
    before = snapshot(app, c)
    assert load_bank_file(app, c, content) == Loaded(50, already=50)
    assert snapshot(app, c) == before
    assert totals(app, c) == Totals(127_500, 0, 127_500, 0)


def test_second_copy_with_one_extra_payment(app: Conn, c: int) -> None:
    load_bank_file(app, c, bank_file(*fifty()))
    extra = ("BK51", "Mill Schools", "2026-11-03", 1_666_000)
    assert load_bank_file(app, c, bank_file(*fifty(), extra)) == Loaded(51, loaded=1, repeat=50)
    assert totals(app, c).received == 127_500 + 1_666_000


@pytest.mark.parametrize(
    "changed",
    [
        ("BK1", "Mill Schools", "2026-11-02", 1_606_000),
        ("BK1", "Mill Schools", "2026-11-03", 1_666_000),
        ("BK1", "Elm Schools", "2026-11-02", 1_666_000),
    ],
)
def test_known_reference_with_other_details_is_held(
    app: Conn, c: int, changed: tuple[str, str, str, int]
) -> None:
    load_bank_file(app, c, bank_file(("BK1", "Mill Schools", "2026-11-02", 1_666_000)))
    new = ("BK2", "Elm Schools", "2026-11-03", 500)
    assert load_bank_file(app, c, bank_file(changed, new)) == Loaded(2, loaded=1, held=1)
    assert totals(app, c).received == 1_666_500  # the held line isn't cash


def test_twins_both_land_and_are_both_flagged(app: Conn, c: int) -> None:
    one = ("BK1", "Mill Schools", "2026-11-02", 1_440_000)
    two = ("BK2", "MILL SCH", "2026-11-02", 1_440_000)  # another name for the same customer
    others = [
        ("BK3", "Elm Schools", "2026-11-02", 1_440_000),
        ("BK4", "Mill Schools", "2026-11-03", 1_440_000),
        ("BK5", "Mill Schools", "2026-11-02", 1_440_001),
    ]
    load_bank_file(app, c, bank_file(one, two, *others))
    assert totals(app, c).received == 5 * 1_440_000 + 1
    assert twins(app, c) == {item(app, c, "BK1"), item(app, c, "BK2")}


@pytest.mark.parametrize("first_is_posted", [False, True])
def test_twin_in_a_later_file(app: Conn, c: int, first_is_posted: bool) -> None:
    load_bank_file(app, c, bank_file(("BK1", "Mill Schools", "2026-11-02", 5_000)))
    first = item(app, c, "BK1")
    assert twins(app, c) == set()
    if first_is_posted:
        send_invoice(app, c, "INV", "C1", 5_000)
        with app.transaction():
            post_match(app, c, first, decide(app, c, first), {"INV": 5_000}, "why")
            app.execute(
                "UPDATE items SET state = 'posted' WHERE copy_id = %s AND id = %s", (c, first)
            )
    load_bank_file(app, c, bank_file(("BK2", "Mill Schools", "2026-11-02", 5_000)))
    second = item(app, c, "BK2")
    assert twins(app, c) == ({second} if first_is_posted else {first, second})


def test_only_an_exact_known_name_finds_the_customer(app: Conn, c: int) -> None:
    names = ["Mill Schools", "MILL SCH", "Mill School", "mill schools", ""]
    rows = [(f"BK{n}", name, "2026-11-02", n) for n, name in enumerate(names, start=1)]
    load_bank_file(app, c, bank_file(*rows))
    found = app.execute(
        "SELECT customer_id FROM payments WHERE copy_id = %s ORDER BY line_no", (c,)
    ).fetchall()
    assert found == [("C1",), ("C1",), (None,), (None,), (None,)]


def test_load_that_stops_at_30_of_51_picks_up_again(
    app: Conn, c: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = bank_file(*fifty(end=51))
    real = bank.post_cash

    def stops_on_line_31(conn: Conn, copy_id: int, item_id: int) -> int:
        if totals(conn, copy_id).received == 46_500:  # lines 1 to 30 add up to this
            raise ConnectionError("stopped")
        return real(conn, copy_id, item_id)

    monkeypatch.setattr(bank, "post_cash", stops_on_line_31)
    with pytest.raises(ConnectionError):
        load_bank_file(app, c, content)
    [stopped] = partial_files(app, c)
    assert (stopped.done, stopped.expected) == (30, 51)
    assert totals(app, c).off_by == 0

    monkeypatch.setattr(bank, "post_cash", real)
    assert load_bank_file(app, c, content) == Loaded(51, loaded=21, already=30)
    assert partial_files(app, c) == []
    assert totals(app, c).received == 132_600


def test_unreadable_file_saves_nothing(app: Conn, c: int) -> None:
    before = snapshot(app, c)
    for bad in (bank_file(*fifty(), ("BK51", "Mill Schools", "soon", 5)), bank_file()):
        with pytest.raises(BadFile):
            load_bank_file(app, c, bad)
    assert snapshot(app, c) == before


def test_two_people_loading_the_same_file_at_once(urls: Urls, app: Conn, c: int) -> None:
    def load(_: int) -> Loaded:
        with psycopg.connect(urls.app, autocommit=True) as conn:
            return load_bank_file(conn, c, bank_file(*fifty()))

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(load, range(2)))
    assert sum(r.loaded for r in results) == 50
    assert sum(r.already for r in results) == 50
    assert totals(app, c).received == 127_500


def test_partial_shows_a_file_with_no_lines_yet(app: Conn, c: int) -> None:
    row = app.execute(
        "INSERT INTO bank_files (copy_id, content_sha256, expected_lines)"
        " VALUES (%s, 'x', 51) RETURNING id",
        (c,),
    ).fetchone()
    assert row is not None
    assert partial_files(app, c) == [Partial(row[0], 0, 51)]
