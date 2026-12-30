import ast
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pytest

import tieout
from tieout.generator.files import answer_key_bytes, month_files
from tieout.generator.month import Month, generate

OCTOBER = date(2026, 10, 1)
SEEDS = (7, 11, 23)


@pytest.fixture(scope="module", params=SEEDS)
def month(request: pytest.FixtureRequest) -> Month:
    return generate(request.param, OCTOBER)


def test_same_seed_gives_identical_bytes() -> None:
    one, two = generate(7, OCTOBER), generate(7, OCTOBER)
    assert month_files(one) == month_files(two)
    assert answer_key_bytes(one) == answer_key_bytes(two)


def test_different_seeds_give_different_months() -> None:
    assert month_files(generate(7, OCTOBER)) != month_files(generate(11, OCTOBER))


def test_size(month: Month) -> None:
    assert len(month.customers) == 35
    assert len({c.name for c in month.customers}) == 35
    assert len({c.company for c in month.customers}) == 3
    assert len({(r.customer_id, r.school) for r in month.routes}) == 111
    assert 7_500 <= len(month.trips) <= 10_000
    assert len({b.bank_ref for b in month.bank_file_second_copy}) == 100


def test_planted_errors_appear_as_often_as_planned(month: Month) -> None:
    assert Counter(e.kind for e in month.planted_errors) == {
        "short_payment": 4,
        "overpayment": 3,
        "no_note": 4,
        "many_invoices": 4,
        "vague_note": 2,
        "unknown_payer": 1,
        "wrong_payer_name": 3,
        "wrong_month": 2,
        "twin_payment": 2,
        "repeat_bank_file": 1,
        "missing_field": 40,
        "duplicate_trip": 24,
        "unknown_route": 12,
        "date_outside_month": 12,
        "late_correction": 6,
    }


def test_second_copy_repeats_the_first_and_adds_one(month: Month) -> None:
    assert month.bank_file_second_copy[:-1] == month.bank_file
    assert len(month.bank_file) == 99


def test_answer_key_covers_every_payment(month: Month) -> None:
    applied: dict[str, int] = defaultdict(int)
    for m in month.matches:
        applied[m.bank_ref] += m.amount_cents
    over = {e.subject_id for e in month.planted_errors if e.kind == "overpayment"}
    for line in month.bank_file_second_copy:
        if line.bank_ref in over:
            assert applied[line.bank_ref] < line.amount_cents
        else:
            assert applied[line.bank_ref] == line.amount_cents


def test_golden_case_is_in_the_month(month: Month) -> None:
    routes = [r for r in month.routes if r.customer_id == "C01"]
    assert [r.daily_rate_cents for r in routes] == [40_000] * 10
    ran = [t for t in month.trips if t.route_id in {r.id for r in routes} and t.status == "ran"]
    assert len(ran) * 40_000 == 8_800_000
    [payment] = [b for b in month.bank_file if b.note.startswith("INV-2610-C01-1.")]
    assert payment.amount_cents == 8_520_000
    trips = {t.id for t in ran}
    late = [c for c in month.corrections if c.trip_id in trips]
    assert [c.status for c in late] == ["missed"] * 3
    assert all(c.corrected_on > payment.paid_on for c in late)


def test_every_held_trip_gets_settled(month: Month) -> None:
    kinds = {"missing_field", "duplicate_trip", "unknown_route", "date_outside_month"}
    held = {e.subject_id for e in month.planted_errors if e.kind in kinds}
    assert held <= {c.trip_id for c in month.corrections}


def test_only_eval_the_scorecard_and_the_generator_can_reach_the_answers() -> None:
    root = Path(tieout.__file__).parent
    allowed = {root / "eval.py", root / "reports" / "scorecard.py", root / "config.py"}
    for path in root.rglob("*.py"):
        if path in allowed or path.is_relative_to(root / "generator"):
            continue
        source = path.read_text()
        imported = {
            name
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Import | ast.ImportFrom)
            for name in [getattr(node, "module", None) or "", *(a.name for a in node.names)]
        }
        if path == root / "run.py":  # may start the generator, but gets back only a folder
            imported -= {"tieout.generator.create", "create_month"}
        assert not any("generator" in name for name in imported), path
        assert "answer_key" not in source, path
        if not path.is_relative_to(root / "db"):
            assert "eval_database_url" not in source, path
