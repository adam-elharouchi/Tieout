"""The checks on an AI answer (DESIGN.md §4.5), and which code can reach the AI at all (I7)."""

import subprocess
import sys
from pathlib import Path

import pytest

from tieout.matching import suggest
from tieout.matching.suggest import Answer, OpenInvoice, Question, check, read_answer

ELM, MILL, SMALL, TWIN = "INV-2610-C12-1", "INV-2610-C12-2", "INV-2610-C12-X", "INV-2610-C12-3"
NOTE = "For Elm Court, and half of Mill Pocket"


def question(*extra: OpenInvoice, cents: int = 5_352_000, note: str = NOTE) -> Question:
    invoices = (
        OpenInvoice(ELM, "Elm Court", "October 2026", 2_794_000),
        OpenInvoice(MILL, "Mill Pocket", "October 2026", 5_116_000),
        OpenInvoice(SMALL, "Mill Pocket", "November 2026", 130_500),
        *extra,
    )
    return Question("Coppervale Valley Schools", "2026-11-08", cents, note, invoices)


def answer(*lines: tuple[str, int], quote: str = NOTE, reason: str = "It names both.") -> Answer:
    return Answer(lines, quote, reason)


def shown(q: Question, a: Answer) -> list[dict[str, int]]:
    return [{x.invoice_id: x.cents for x in s.lines} for s in check(q, a)]


def test_a_right_answer_is_shown_with_its_reason() -> None:
    [found] = check(question(), answer((ELM, 2_794_000), (MILL, 2_558_000)))
    assert {x.invoice_id: x.cents for x in found.lines} == {ELM: 2_794_000, MILL: 2_558_000}
    assert found.reason == f'The note says "{NOTE}". It names both.'
    assert all(x.credit_cents == 0 for x in found.lines)


@pytest.mark.parametrize(
    "wrong",
    [
        ("INV-2610-C99-1", 2_794_000),  # invented, or another customer's: neither is on the list
        (ELM, 2_794_001),  # more than it owes
        (ELM, 0),
        (ELM, -5),
    ],
)
def test_a_wrong_invoice_is_dropped_and_the_rest_filled_in(wrong: tuple[str, int]) -> None:
    other = OpenInvoice(TWIN, "Kite Field", "October 2026", 2_794_000)
    q = question(other) if wrong[0] == ELM else question()
    [found] = check(q, answer(wrong, (MILL, 2_558_000), reason="Because of INV-2610-C99-1."))
    filled = TWIN if wrong[0] == ELM else ELM
    assert {x.invoice_id: x.cents for x in found.lines} == {filled: 2_794_000, MILL: 2_558_000}
    assert "INV-2610-C99-1" not in found.reason  # its reason was about a different answer
    assert "left out" in found.reason


def test_two_sets_that_fit_are_both_shown() -> None:
    q = question(OpenInvoice(TWIN, "Kite Field", "October 2026", 2_794_000))
    assert shown(q, answer((MILL, 2_558_000))) == [
        {MILL: 2_558_000, ELM: 2_794_000},
        {MILL: 2_558_000, TWIN: 2_794_000},
    ]


@pytest.mark.parametrize(
    "lines",
    [
        [],
        [("INV-2610-C99-1", 5_352_000)],  # nothing real is left
        [(ELM, 2_794_000), (MILL, 2_558_001)],  # one cent too much
        [(ELM, 2_794_000), (MILL, 2_000_000)],  # too little, and nothing else fits
        [(ELM, 1_000_000), (ELM, 1_794_000), (MILL, 2_558_000)],  # listed twice
    ],
)
def test_sums_that_cannot_be_fixed_show_nothing(lines: list[tuple[str, int]]) -> None:
    assert check(question(), answer(*lines)) == ()


@pytest.mark.parametrize(
    ("quote", "reason"),
    [
        ("per our October statement", "It names both."),
        ("", "It names both."),
        ("  ", "It names both."),
        ("For Elm Cou", "It names both."),  # part of a word
        (NOTE, 'It also says "per our October statement".'),
        (NOTE, "It also says “per our October statement”."),
        (NOTE, " "),
    ],
)
def test_a_false_quote_discards_an_answer_that_adds_up(quote: str, reason: str) -> None:
    a = answer((ELM, 2_794_000), (MILL, 2_558_000), quote=quote, reason=reason)
    assert check(question(), a) == ()


def test_capitals_and_spacing_do_not_make_a_quote_false() -> None:
    a = answer((ELM, 2_794_000), (MILL, 2_558_000), quote="for  elm court")
    assert len(check(question(), a)) == 1


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {"invoices": [], "quote": "x"},
        {"invoices": [], "quote": "x", "reason": "y", "post": True},
        {"invoices": "x", "quote": "x", "reason": "y"},
        {"invoices": [], "quote": 1, "reason": "y"},
        {"invoices": [{"invoice_id": "A", "amount_cents": 1.5}], "quote": "x", "reason": "y"},
        {"invoices": [{"invoice_id": "A", "amount_cents": True}], "quote": "x", "reason": "y"},
        {"invoices": [{"invoice_id": "A", "amount_cents": "5"}], "quote": "x", "reason": "y"},
    ],
)
def test_answers_with_the_wrong_shape_are_refused(data: object) -> None:
    with pytest.raises(ValueError):
        read_answer(data)


def test_every_committed_answer_can_be_read_and_matches_its_question() -> None:
    import json

    for path in suggest.ANSWERS.glob("*.json"):
        saved = json.loads(path.read_text())
        read_answer(saved["answer"])
        asked = saved["question"]
        invoices = tuple(OpenInvoice(**x) for x in asked.pop("invoices"))
        assert Question(**asked, invoices=invoices).key == path.stem


def test_the_site_and_the_monthly_run_never_load_the_ai_library() -> None:
    code = (
        "import sys, tieout.web.app, tieout.run, tieout.eval;"
        "sys.exit('google.genai' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_only_the_command_imports_the_ai_library() -> None:
    root = Path(suggest.__file__).parents[1]
    users = {p.name for p in root.rglob("*.py") if "google.genai" in p.read_text()}
    assert users == {"suggest.py"}
    assert "google.genai" not in Path(suggest.__file__).read_text()
