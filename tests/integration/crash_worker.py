"""A real process that runs one posting job and can stop at any step, waiting to be killed.

Run by test_crash.py. The product code is untouched: the connection counts the statements it
sends, and the process stops right after the chosen one. Then the test sends SIGKILL.
"""

import json
import os
import sys
import time
from datetime import date

import psycopg

from tieout import review
from tieout.bank import COLUMNS, load_bank_file
from tieout.matching.rules import Applied, MissedTrip

INV = "INV-2610-C1-1"
OTHER = "INV-2610-C2-1"
BANK_FILE = "\n".join(
    [
        ",".join(COLUMNS),
        f"BK1,Alder,2026-11-10,90000,{INV}",
        f"BK2,Birch,2026-11-10,50000,{OTHER}",
        "BK3,Alder,2026-11-11,1234,no idea",
        "BK4,Unknown payer,2026-11-12,777,",
        "",
    ]
).encode()
SHORT_PAY = [Applied(INV, 60_000, (MissedTrip(f"{INV}-1", 30_000),))]


def run(conn: psycopg.Connection, job: str, copy_id: int, item: int) -> str:
    match job:
        case "accept":
            done = review.accept(conn, copy_id, item, 1, "clerk", SHORT_PAY, "short pay", 2)
        case "reissue" | "credit":
            done = review.accept_correction(
                conn, copy_id, item, 1, "clerk", job, date(2026, 11, 20)
            )
        case "repost":
            right = [Applied(OTHER, 50_000)]
            done = review.reverse_and_repost(conn, copy_id, item, 3, "clerk", "wrong", right)
        case "match":
            review.match_new_payments(conn, copy_id)
            return "ran"
        case "bank":
            load_bank_file(conn, copy_id, BANK_FILE)
            return "ran"
        case _:
            raise ValueError(job)
    return "saved" if done.saved else "already"


def main() -> None:
    job, stop_at, work = sys.argv[1], int(sys.argv[2]), json.loads(sys.argv[3])
    sent = 0

    class StoppingCursor(psycopg.Cursor):
        def execute(self, *args: object, **kwargs: object) -> "StoppingCursor":
            nonlocal sent
            super().execute(*args, **kwargs)
            sent += 1
            if sent == stop_at:
                wait_to_be_killed(f"stopped {sent}")
            return self

    with psycopg.connect(
        os.environ["CRASH_TEST_URL"],
        autocommit=True,
        cursor_factory=StoppingCursor,
        options="-c statement_timeout=20s",
    ) as conn:
        results = [run(conn, job, copy_id, item) for copy_id, item in work]
        if stop_at:  # everything is saved, but nobody has been told yet
            wait_to_be_killed(f"finished {sent}")
        print(json.dumps(results))


def wait_to_be_killed(said: str) -> None:
    print(said, flush=True)
    time.sleep(60)
    sys.exit("Nobody killed this process.")


if __name__ == "__main__":
    main()
