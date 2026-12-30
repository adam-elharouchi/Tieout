"""Run simulated months and compare every automatic posting with the answer key (DESIGN.md §1.4).

Run with: python -m tieout.eval --seeds 7,11,23
Exits non-zero if any automatic posting is wrong, or any month posts under 70% automatically.
"""

import argparse
import sys
from collections import defaultdict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from tieout import config
from tieout.run import run_month

TARGET_PERCENT = 70

Matches = Mapping[str, Mapping[str, int]]  # bank reference -> invoice -> cents


@dataclass(frozen=True)
class Score:
    payments: int
    posted: int
    wrong: tuple[str, ...]  # bank references

    @property
    def passes(self) -> bool:
        enough = self.posted * 100 >= self.payments * TARGET_PERCENT
        return self.payments > 0 and enough and not self.wrong


def score(payments: int, posted: Matches, answers: Matches) -> Score:
    """A posting is right only if its invoices and amounts are exactly the answer key's."""
    wrong = (ref for ref, lines in posted.items() if lines != answers.get(ref))
    return Score(payments, len(posted), tuple(sorted(wrong)))


def score_copy(conn: psycopg.Connection, copy_id: int) -> Score:
    """Counts every automatic posting, including any that a person reversed later."""
    row = conn.execute("SELECT count(*) FROM payments WHERE copy_id = %s", (copy_id,)).fetchone()
    assert row is not None
    posted = conn.execute(
        "SELECT p.bank_ref, l.invoice_id, l.credit_cents FROM decisions d"
        " JOIN ledger_entries e ON e.copy_id = d.copy_id AND e.item_id = d.item_id"
        "   AND e.round = d.round AND e.kind = 'match'"
        " JOIN ledger_lines l ON l.copy_id = e.copy_id AND l.entry_id = e.id"
        "   AND l.account = 'accounts_receivable'"
        " JOIN payments p ON p.copy_id = d.copy_id AND p.item_id = d.item_id"
        " WHERE d.copy_id = %s AND d.decided_by = 'auto'",
        (copy_id,),
    )
    answers = conn.execute(
        "SELECT bank_ref, invoice_id, amount_cents FROM answer_key.matches WHERE copy_id = %s",
        (copy_id,),
    )
    return score(row[0], _by_payment(posted), _by_payment(answers))


def _by_payment(rows: psycopg.Cursor) -> dict[str, dict[str, int]]:
    found: dict[str, dict[str, int]] = defaultdict(dict)
    for ref, invoice, cents in rows:
        found[ref][invoice] = cents
    return dict(found)


def evaluate(seed: int, month: date) -> tuple[str, Score]:
    name = run_month(seed, month).copy_name
    with psycopg.connect(config.eval_database_url(), autocommit=True, connect_timeout=5) as conn:
        row = conn.execute("SELECT id FROM copies WHERE name = %s", (name,)).fetchone()
        assert row is not None
        return name, score_copy(conn, row[0])


def report(results: list[tuple[str, Score]]) -> str:
    out = ["Simulated months, checked against the answer key", ""]
    out.append(f"{'MONTH':<24}{'PAYMENTS':>10}{'AUTOMATIC':>11}{'RATE':>7}{'WRONG':>7}")
    for name, s in results:
        rate = f"{s.posted * 100 // s.payments if s.payments else 0}%"
        out.append(f"{name:<24}{s.payments:>10}{s.posted:>11}{rate:>7}{len(s.wrong):>7}")
        out += [f"  wrong: {ref}" for ref in s.wrong]
    good = all(s.passes for _, s in results)
    out += ["", f"Target: 0 wrong, and at least {TARGET_PERCENT}% in every month."]
    return "\n".join([*out, "PASS" if good else "FAIL"])


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tieout.eval")
    parser.add_argument("--seeds", default="7,11,23", help="default 7,11,23")
    parser.add_argument("--month", default="2026-10", help="default 2026-10")
    args = parser.parse_args()
    seeds = list(dict.fromkeys(int(s) for s in args.seeds.split(",")))
    month = datetime.strptime(args.month, "%Y-%m").date()
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda seed: evaluate(seed, month), seeds))
    print(report(results))
    return 0 if all(s.passes for _, s in results) else 1


if __name__ == "__main__":
    sys.exit(main())
