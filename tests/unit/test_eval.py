"""How eval counts (DESIGN.md §1.4, §4.4)."""

import pytest

from tieout.eval import Score, report, score

ANSWERS = {f"BK{n}": {f"INV{n}": 100} for n in range(1, 11)}


def first(n: int) -> dict[str, dict[str, int]]:
    return dict(list(ANSWERS.items())[:n])


def test_exact_matches_are_right() -> None:
    assert score(10, first(7), ANSWERS) == Score(10, 7, ())


@pytest.mark.parametrize(
    "posted",
    [
        {"INV2": 100},  # another invoice
        {"INV1": 99},  # another amount
        {"INV1": 100, "INV2": 100},  # one invoice too many
        {},
    ],
)
def test_anything_else_is_wrong(posted: dict[str, int]) -> None:
    found = score(10, {**first(8), "BK1": posted}, ANSWERS)
    assert found.wrong == ("BK1",)
    assert not found.passes
    assert report([("m", found)]).endswith("FAIL")


def test_a_payment_with_no_answer_is_wrong() -> None:
    assert score(10, {**first(8), "BK99": {"INV1": 100}}, ANSWERS).wrong == ("BK99",)


@pytest.mark.parametrize(("posted", "passes"), [(6, False), (7, True)])
def test_seventy_percent_is_enough(posted: int, passes: bool) -> None:
    assert score(10, first(posted), ANSWERS).passes is passes


def test_an_empty_month_fails() -> None:
    assert not score(0, {}, {}).passes


def test_one_bad_month_fails_them_all_and_the_label_is_there() -> None:
    text = report([("good", Score(10, 8, ())), ("bad", Score(10, 6, ()))])
    assert text.endswith("FAIL")
    assert text.startswith("Simulated months")
