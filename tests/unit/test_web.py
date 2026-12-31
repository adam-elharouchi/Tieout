"""The Edit form's rules (DESIGN.md §8.6) and the design system's banned list."""

import re
from pathlib import Path

import pytest

from tieout.matching.rules import Applied, MissedTrip
from tieout.web.app import app
from tieout.web.forms import Choosable, NotReady, cents, edited

STATIC = Path(app.root_path) / "static"
T1, T2 = MissedTrip("t1", 40_000), MissedTrip("t2", 40_000)
CHOICES = {
    "A": Choosable("A", 8_800_000, (T1, T2)),
    "B": Choosable("B", 50_000, (MissedTrip("t3", 1_000),)),
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [("85,200.00", 8_520_000), ("$85,200", 8_520_000), (" 85200.05 ", 8_520_005), ("0.10", 10)],
)
def test_amounts_people_type(text: str, expected: int) -> None:
    assert cents(text) == expected


@pytest.mark.parametrize(
    "text",
    ["-5", "1.5", "1.234", "85.200,00", "8,52,00", "1e5", "(5.00)", "abc", "٣", "9" * 11],
)
def test_amounts_that_are_refused(text: str) -> None:
    with pytest.raises(NotReady, match="isn't an amount"):
        cents(text)


def test_edit_credits_only_the_ticked_trips() -> None:
    lines = edited(8_520_000, CHOICES, {"A": "85,200.00", "B": ""}, ["t2"])
    assert lines == [Applied("A", 8_520_000, (T2,))]


@pytest.mark.parametrize(
    ("amounts", "ticked", "why"),
    [
        ({}, [], "at least one"),
        ({"A": "0.00"}, [], "at least one"),
        ({"C": "5.00"}, [], "can't be chosen"),
        ({"A": "5.00"}, ["t9"], "can't be credited"),
        ({"A": ""}, ["t1"], "Type an amount for A"),
        ({"B": "500.01"}, [], "too much"),
        ({"B": "495.00"}, ["t3"], "with a 10.00 credit is too much"),
        ({"A": "5.00", "B": "5.00"}, ["t1", "t3"], "can credit one invoice"),
        ({"A": "85,200.00", "B": "0.01"}, [], "add up to 85,200.01, but the payment is 85,200.00"),
    ],
)
def test_edits_that_are_refused(amounts: dict[str, str], ticked: list[str], why: str) -> None:
    with pytest.raises(NotReady, match=re.escape(why)):
        edited(8_520_000, CHOICES, amounts, ticked)


def test_nothing_from_the_banned_list_in_the_css() -> None:
    css = "".join(p.read_text() for p in STATIC.glob("*.css"))
    for banned in ("gradient", "box-shadow", "text-shadow", "Inter", "Roboto", "system-ui"):
        assert banned not in css
    assert set(re.findall(r"border-radius:\s*([^;]+);", css)) == {"var(--radius)"}
