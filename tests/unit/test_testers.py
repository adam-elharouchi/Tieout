"""How the simulated testers are scored (DESIGN.md §9.5, §9.9)."""

import socket
from datetime import timedelta

import pytest

from tests.testers import run
from tests.testers.score import Done, Result, report
from tests.visual import serve

RIGHT, WRONG = {"INV-1": 40_000}, {"INV-2": 40_000}


def result(tester: str, *items: Done, finished: bool = True, problems: tuple = ()) -> Result:
    return Result(
        tester, "copy", finished, items, timedelta(seconds=5), timedelta(seconds=12), (), problems
    )


def test_a_mistake_fixed_later_is_wrong_at_first_only() -> None:
    rejected = Done(1, RIGHT, first={}, final=RIGHT)
    assert rejected.wrong_first and not rejected.wrong_last


def test_a_wrong_suggestion_nobody_noticed_is_wrong_at_both() -> None:
    accepted = Done(1, RIGHT, first=WRONG, final=WRONG)
    assert accepted.wrong_first and accepted.wrong_last


def test_the_right_invoice_with_the_wrong_amount_is_wrong() -> None:
    assert Done(1, RIGHT, first={"INV-1": 20_000}, final=RIGHT).wrong_first


def test_an_item_nobody_decided_is_left_not_wrong() -> None:
    left = Done(1, RIGHT, first=None, final={})
    assert not left.wrong_first and not left.wrong_last
    row = report("practice", [result("T2", left, Done(2, RIGHT, RIGHT, RIGHT))], []).splitlines()[4]
    assert row.split()[:6] == ["T2", "1", "1", "0", "of", "1"]


def test_every_report_says_the_testers_are_simulated() -> None:
    text = report("practice", [result("T1", Done(1, RIGHT, RIGHT, RIGHT))], ["a note"])
    assert text.startswith("SIMULATED TESTERS")
    assert "say nothing about how fast a person works" in text
    assert text.endswith("a note")


def test_a_broken_run_is_listed_but_its_numbers_are_not() -> None:
    text = report("live", [result("T3", Done(1, RIGHT, WRONG, WRONG), finished=False)], [])
    assert "T3    broken run, not counted (copy)" in text
    assert "wrong at first" not in text and "1 of 1" not in text


def test_a_second_posting_and_books_that_do_not_tie_are_reported() -> None:
    twice = Done(7, RIGHT, RIGHT, RIGHT, postings=2)
    text = report("live", [result("T4", twice, problems=("off by 1.00",))], [])
    assert "T4 posted more than once: exception 1" in text
    assert "T4 books: off by 1.00" in text and "NOT every copy ties" in text


def test_a_second_practice_run_stops_before_it_touches_the_first_ones_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reset(name: str) -> None:
        raise AssertionError("the first run's database was reset")

    monkeypatch.setattr(serve, "fresh_database", reset)
    with socket.create_server(("127.0.0.1", 0)) as first:
        monkeypatch.setattr(run, "PORT", first.getsockname()[1], raising=False)
        with pytest.raises(SystemExit, match="already running"):
            run.practice_site()
