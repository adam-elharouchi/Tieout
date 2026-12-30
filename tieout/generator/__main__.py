"""Run with: python -m tieout.generator --seed 7 --month 2026-10"""

import argparse
from datetime import date, datetime

from tieout.generator.create import create_month


def _month(text: str) -> date:
    return datetime.strptime(text, "%Y-%m").date()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tieout.generator")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--month", type=_month, required=True, help="for example 2026-10")
    args = parser.parse_args()

    made = create_month(args.seed, args.month)
    print(made.summary)
    print(f"files:      {made.folder}/")
    print(f"database:   {made.copy_name}")
    print("answer key: in the database only, locked")


if __name__ == "__main__":
    main()
