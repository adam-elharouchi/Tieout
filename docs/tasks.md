# Tieout tasks

Generated from the approved sections of DESIGN.md. Sessions 3 to 5 get added once §1 and §8 to §11 are approved.
"Build" is Claude Code's estimated time. Adam's time to run and check each item isn't estimated. The session budget is 4 h.

## Session 2: scaffold

| # | Task | Design | Done when | Build |
|---|---|---|---|---|
| 2.1 | Project setup: pinned packages, ruff and pytest config, local Postgres 17, `.env.example`, CI | CLAUDE.md, tech stack | `ruff` and `pytest` pass locally, and a test reaches Postgres 17 | 5 min |
| 2.2 | Migrations from the §6 SQL, unchanged, plus the `tieout_app` and `tieout_eval` users | §6, §5.4 | Tests try to edit, delete and truncate the ledger, post an unbalanced entry and read the answer key, and all are refused | 10 min |
| 2.3 | Seeded generator: trips, bank file and answer key | §2 | The same seed gives identical bytes twice, all 12 planted error types appear in the planned numbers, and the app's database user can't read the key | 15 min |
| 2.4 | `handoff.py`, pure | §3.1, §3.2 | One test per rule, and one bad trip holds only its own line | 5 min |
| 2.5 | `billing.py`, pure, in cents | §3.2, §2 | Good trips × daily rate gives the invoice lines, and one command makes a month, checks it and prints invoices | 5 min |
| 2.6 | Golden case fixtures | §3.3, CLAUDE.md golden case | $88,000 when the log is corrected late, and $86,800 when it was right before billing | 5 min |

Work stops after each task for Adam to run it.
