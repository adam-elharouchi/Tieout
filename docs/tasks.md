# Tieout tasks

Generated from DESIGN.md, with every section approved. Task list approved by Adam on 2026-12-30.
"Build" is Claude Code's estimated time. Adam's time to run and check each item isn't estimated, and it comes out of the same session budget: 4 h for Session 2, 5 h for Session 3, 4 h for Session 4 and 3 h for Session 5.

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

## Session 3: core

Before it starts: Adam writes ADR-0001 to ADR-0003.

| # | Task | Design | Done when | Build |
|---|---|---|---|---|
| 3.1 | Ledger posting and reversal. Invoices are saved and posted | §5 | Property tests pass for I1 and I2, every case in §5.2 gives the right entries, and a reversal leaves the original row alone | 10 min |
| 3.2 | Bank file load, one payment at a time | §4.1, §4.2, §7.2, ADR-0001 | The same file twice changes nothing (I3), one extra payment loads alone, twins both load flagged, changed details are held, and "30 of 51" resumes | 10 min |
| 3.3 | `matching/rules.py`, pure, rules 1 to 4 and 6 in order | §4.3, §4.4, `docs/matching.md`, ADR-0002 | One test per rule, each match records its rule, and a payment with two customers goes straight to a person | 10 min |
| 3.4 | Posting flow: accept, reject, disagree, reverse and repost. Totals must tie before every posting | §7, §6.3, §10, ADR-0003 | Accept is one transaction, pressing it again shows the existing result, and totals broken on purpose in a test stop all posting in that copy | 15 min |
| 3.5 | Late corrections: credit, or cancel and reissue | §3.3 | All 6 planted corrections end up right, and no trip is credited twice | 10 min |
| 3.6 | Crash test with a real process and SIGKILL | §7.2, I4 | Killed at every step, restarted, Accept pressed again: exactly one posting each time | 10 min |
| 3.7 | Two people accept at once, on two real connections | §7.4, I5 | One posting, and the second person sees who decided, what and when | 5 min |
| 3.8 | `ledger check` and `eval.py`, both added to CI | §1.4, §4.4 | Seeds 7, 11 and 23 show 0 wrong automatic postings and at least 70% posted automatically. CI fails on any wrong one | 10 min |
| 3.9 | Golden case, start to finish | CLAUDE.md golden case | Credit $1,200, $1,600 left open, I2 holds, and Adam sees the ledger rows | 5 min |

**Gate:** if 3.6 and 3.9 don't pass once the 5 hours are used, cut in the order in §11.
If a rule causes a wrong match, Adam changes `docs/matching.md`, not Claude Code.

## Session 4: queue, reports, deploy

Before it starts: Adam writes ADR-0004 and creates the Render and Neon accounts.

| # | Task | Design | Done when | Build |
|---|---|---|---|---|
| 4.1 | Static `/queue` and `/item` screens with hardcoded data | §8.1, CLAUDE.md design system | The screenshot loop is done at 390 and 1440 px, and Adam approves the look and the wording | 15 min |
| 4.2 | Second migration: link code, purpose and handed-out time on `copies`, and a table for first opens | §9.6 | Adam approves the SQL first, §6 matches the migration, and the app can't change anything else on `copies` | 5 min |
| 4.3 | Working queue and item pages, with keyboard actions, edit and decision log | §8.1, §8.2, §1.1, §10 | Accept works only on the item page, AI suggestions need ticks, items already looked at show who and when, and the page checks by itself after a lost connection | 20 min |
| 4.4 | `matching/suggest.py` (rule 5), with saved answers | §4.5, §10 | I7 holds against an invented invoice, another customer's invoice and wrong sums. A second run asks only for missing answers, and it stops at 300 calls | 15 min |
| 4.5 | `/aging`, `/scorecard`, `/ledger` and both baselines | §8.3 to §8.5 | Aging equals the ledger's receivables, the 45-day flag is tested, and every measure is labeled "simulated month" | 20 min |
| 4.6 | Excel export | I8 | Its total equals aging and the ledger, and text starting with "=" stays text | 5 min |
| 4.7 | Tester links, time per item, the read-only month and "Try it" | §9.2, §9.4 | A wrong link shows nothing, two visitors never get the same copy, and an empty pool shows the read-only month | 10 min |
| 4.8 | Deploy, plus the GitHub Actions job that makes copies | §9.1, §9.3, ADR-0004 | The live site has no AI key and can't call the AI, and one copy's real size is measured against the 3 MB estimate | 15 min |
| 4.9 | Scripts for T1 to T5 | `docs/sessions.md`, §9.5 | All five finish a practice run against the local site, and every result is labeled "simulated testers" | 15 min |

Adam also writes `docs/user-guide.md` and `docs/process-map.md`, then clears 20 exceptions on the live site using only the guide.

## Saturday, January 2: simulated testers

| # | Task | Design | Done when | Build |
|---|---|---|---|---|
| T.1 | Run T1 to T5 on the live site, then `ledger check` | §9.4 to §9.6 | Each works the same 20 exceptions, medians and error rates are recorded exactly, and broken runs are listed but not counted | 10 min, plus the scripts' run time (T3 alone waits 20 minutes) |

## Session 5: test and ship

| # | Task | Design | Done when | Build |
|---|---|---|---|---|
| 5.1 | Sort the tester findings: bug, unclear guide or design gap | `docs/sessions.md` | Adam confirms the list before anything is fixed | 5 min |
| 5.2 | Fix the confirmed bugs | Depends on the bug | Each one starts with a failing test | Depends on the findings |
| 5.3 | README, which Adam edits | §1.4, §8.5 | Simulated month and simulated tester results are in separate, labeled tables, and it says no real users tested it | 10 min |
| 5.4 | Walk through "Definition of done" | CLAUDE.md | Every box has a test name, a URL or a query result | 10 min |

Adam also records the demo GIF and writes the retro and the LinkedIn post.
