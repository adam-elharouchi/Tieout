# Tieout — CLAUDE.md

## Purpose
Tieout is a trip-to-cash system for a **fictional** bus company, Larkfield Transit. It:
1. generates a month of routes, trips and bank payments with planted errors,
2. checks trip data before it's billed,
3. turns clean trips into invoices,
4. matches payments to invoices with rules, and asks AI for suggestions only on the leftovers,
5. sends every unclear match to a person,
6. posts approved results to an append-only, double-entry ledger,
7. reads aging, a before/after scorecard and an Excel export from that ledger.

The core of the product is **proof**. The generator knows the right answers, so wrong matches can be counted, and cash received must always equal cash applied plus unapplied cash.

**Demo moment (under 60 seconds):** a district owes $88,000 and pays $85,200 → Tieout finds the $2,800 gap and pulls the trip log → proposes a $1,200 credit and leaves $1,600 open, with reasons → a person approves → aging updates → kill the server mid-posting, restart, and nothing posts twice.

**Portfolio line:** "I built a trip-to-cash system where AI suggests and people approve, then measured the drop in exceptions and rework against a baseline."

**Testers:** five simulated testers (T1–T5), no real users, so this project doesn't claim L5. **Tester run:** Saturday, January 2, 2027. **Shipped:** Sunday, January 3, 2027.

---

## Collaboration mode (read first, every session)
Adam designs. Claude reviews, then implements.

### Who writes what
| Adam writes | Claude writes, only after Adam approves the matching DESIGN.md section |
|---|---|
| `DESIGN.md`, every section | Implementation code |
| Every ADR in `docs/adr/` | Tests, fixtures, CI config |
| First draft of the SQL schema and chart of accounts | Refactors Adam asks for |
| Matching rules (`docs/matching.md`) | Templates and CSS from the approved spec |
| `docs/user-guide.md` and `docs/process-map.md` | README prose, which Adam edits |
| All user-facing copy | |

### Plan Mode review protocol
- **Do not propose an architecture.** Read `DESIGN.md` and review it.
- Ask **one question at a time**, at most 3 per round, then wait.
- Aim every question at correctness, failure modes, financial control, testability or the Saturday tester date.
- Challenge **at least one decision in every section, using a concrete situation**. Example: "The bank sends Monday's file again on Tuesday with one extra payment. Walk me through what your design does."
- **After Adam answers, say whether there's a better way.** If there is, describe it, explain why it's better using the same situation, and say what it costs. If his way holds up, say so and why. Don't invent an alternative just to have one.
- **Adam answers first.** Never give the better way in the same message as the situation. If he says "I don't know", give 2–3 options with trade-offs, let him pick, then tell him which one you'd choose and why.
- Adam makes the final call. He updates DESIGN.md, and writes an ADR when the decision changes or was a close one.
- Mark sections explicitly: `§5 Ledger: APPROVED`. Write no code for a section before that.
- When every section is approved, generate `docs/tasks.md`: ordered tasks, each with its DESIGN.md section, an acceptance check and a time estimate.

### During implementation
- State which DESIGN.md section you're implementing before any non-trivial code.
- If the code needs a decision DESIGN.md doesn't cover, **stop and ask**.
- If you find a design flaw, stop and explain. Adam updates DESIGN.md or writes an ADR first.

---

## Invariants (never break these; each one has a test)
| ID | Rule |
|---|---|
| I1 | Every journal entry balances: debits = credits |
| I2 | Cash received = cash applied + unapplied cash |
| I3 | Loading the same bank file twice changes nothing the second time |
| I4 | A crash at any point during posting leads to exactly one posting after restart |
| I5 | Two people approving the same item produces one posting |
| I6 | Ledger rows are never updated or deleted. Corrections are new reversing entries. The database enforces this, not only the app |
| I7 | AI output can only create a suggestion. No code path lets it post |
| I8 | Aging total = the ledger's accounts receivable balance = the Excel export total |

---

## Tech stack (pin these versions)
| Package | Version | Role |
|---|---|---|
| Python | 3.13 | Runtime |
| flask | 3.1.3 | Web app, Jinja2 templates |
| gunicorn | 27.0.1 | Production server |
| psycopg[binary] | 3.3.11 | Postgres driver. Plain SQL, no ORM |
| google-genai | 3.12.0 | AI suggestions, with JSON schema output (`response_format`) |
| openpyxl | 3.1.5 | Excel export |
| python-dotenv | 1.2.5 | Local env vars |
| pytest | 9.2.0 | Tests |
| hypothesis | 6.179.0 | Property tests for I1 and I2 |
| ruff | 0.17.8 | Lint and format |
| @playwright/test (Node 22) | 1.66.1 | Screenshot loop only |
| @fontsource/courier-prime, @fontsource/archivo-narrow | 6.0.0 | Self-hosted fonts |

Database: Postgres 17, run locally with `docker compose`. Hosting is decided in DESIGN.md §9.
Model: `gemini-3.5-flash-lite`, set in config.

---

## Starting folder layout (DESIGN.md may change it; if so, update this)
```
tieout/
├── CLAUDE.md
├── DESIGN.md                  # Adam
├── README.md
├── docker-compose.yml
├── docs/
│   ├── adr/                   # Adam
│   ├── matching.md            # Adam: the rules, in order
│   ├── process-map.md         # Adam
│   ├── user-guide.md          # Adam: one page
│   ├── sessions.md
│   └── tasks.md               # generated from the approved design
├── tieout/
│   ├── config.py
│   ├── generator/             # seeded month + planted errors + answer key
│   ├── handoff.py             # trip checks (pure)
│   ├── billing.py             # trips + contract rates → invoice lines (pure)
│   ├── bank.py                # bank file load
│   ├── matching/              # rules.py (pure), suggest.py (AI), evidence.py
│   ├── ledger/                # accounts, posting, reversal, invariants
│   ├── review.py              # approval queue state changes
│   ├── copies.py              # tester links, Try it copies, the read-only month
│   ├── reports/               # aging.py, scorecard.py, export.py
│   ├── eval.py                # compares results with the answer key
│   ├── db/                    # migrations/, migrate.py, logins.py
│   └── web/                   # app.py, templates/, static/tokens.css
├── tests/{unit,integration,golden,visual,testers}/  # testers: T1 to T5
├── render.yaml                # the live site
└── .github/workflows/         # ci.yml, copies.yml (makes copies on the live site)
```

## Commands
```bash
docker compose up -d db
uv venv --python 3.13 .venv && source .venv/bin/activate
cp -n .env.example .env
uv pip install -e ".[dev]"
python -m tieout.db.migrate
python -m tieout.generator --seed 7 --month 2026-10     # writes trips, bank file, answer key
python -m tieout.run --seed 7                           # handoff → billing → matching → posting
python -m tieout.run --seed 7 --baseline                # same month, both baselines (DESIGN.md §8.5)
python -m tieout.ledger check                           # I1, I2, I8; exits non-zero on failure
python -m tieout.eval --seeds 7,11,23                   # match rate and wrong-match count
python -m tieout.suggest --seed 7                       # calls the AI once, caches the answers
python -m tieout.copies make --purpose tester --count 5 # private links (DESIGN.md §9.2)
python -m tieout.copies times --copy NAME                # time per item (DESIGN.md §9.4)
python -m tests.testers.run --practice                  # T1 to T5 on a throwaway database
flask --app tieout.web.app run --port 5003
pytest
ruff check . && ruff format --check .
npm run shots
```
CI runs ruff, pytest (with a Postgres service), `ledger check` and `eval`. CI makes no AI calls; AI answers come from committed fixtures.

---

## Non-negotiable rules
- **Money is integer cents.** Never floats, in code, SQL or JSON.
- **Fictional data only.** No real company, customer, rider, employee or contact, in code, data, docs or commits. No rider names at all, only made-up IDs.
- **The answer key is off limits.** Only `eval.py`, `scorecard.py` and tests may read it. Matching and AI prompts never see it.
- **AI cost and safety.** The public site never calls the AI; it reads cached suggestions. The key lives in local env vars only. Stop at 300 calls a run.
- **AI output is untrusted.** Validate the schema, check that every invoice ID exists and belongs to that customer, and check that the amounts add up. If a check fails, drop the invalid invoices and search that customer's other open invoices for the remaining amount (DESIGN.md §4.5). If that doesn't reach the exact total, discard it and send the item to a person with no suggestion.
- **Excel export.** Write customer-supplied text as text, so a value starting with `=` can't run as a formula.
- **Honest numbers.** Label scorecard results "simulated month" and tester results "simulated testers", everywhere they appear, including the README and any post. Tester time and error rate come from scripts, so never present them as human performance, usability or adoption.
- **Secrets** live in env vars. `.env` is gitignored; `.env.example` is committed.

---

## Golden case (tests/golden/short_pay)
- 10 routes × 22 days × $400 = **$88,000** invoiced.
- Payment **$85,200**, so **$2,800** short. Remittance text: Route 7 missed 5 days ($2,000) and late fees ($800).
- After the invoice went out, Operations corrected the log: Route 7 missed 3 days and ran on the other 2.
- Expected: credit **$1,200** (3 × $400), and **$1,600** stays open: $800 for the 2 days that ran, $800 disputed late fees.
- A variant where the log was right **before** billing must be stopped at the handoff check, giving an $86,800 invoice.

---

## Design system (read before any template)
**Anchor: green-bar computer paper.** White sheets, pale green bands, a tractor-feed edge, typewriter figures, red ink for reversals. Three words: **ruled, exact, unhurried.**

```css
:root {
  --sheet: #ffffff; --bar: #e3f0e4; --ink: #1b2430; --soft: #55606d;
  --rule: #b9cdbb; --stamp: #b3261e; --tie: #1f6b3a;
  --font-figures: "Courier Prime", "Courier New", monospace;
  --font-labels: "Archivo Narrow", "Arial Narrow", sans-serif;
  --text-sm: 0.875rem; --text-md: 1rem; --text-lg: 1.25rem; --text-xl: 1.75rem;
  --s-1: 4px; --s-2: 8px; --s-3: 12px; --s-4: 16px; --s-5: 24px; --s-6: 32px;
  --radius: 0;
}
```
- `--tie` appears only when totals agree, `--stamp` only for reversals and breaks. Always pair them with words (`TIES`, `OFF BY 12.00`).
- Amounts are right-aligned with the decimals lined up. Negatives use parentheses.
- The tie-out line sits at the foot of every page: `RECEIVED 85,200.00 = APPLIED 85,200.00 + UNAPPLIED 0.00 · TIES`.

**Pages:** `/queue` (exceptions), `/item/<id>` (payment, invoices, trip evidence, suggestion, decision), `/aging`, `/scorecard`, `/ledger`.

**Queue is keyboard-first:** `J`/`K` move, `A` accept, `E` edit, `R` reject. Every action also has a visible button.

### BANNED
- Inter, Roboto, Arial or system-ui as a visible typeface
- Gradients, purple or indigo, dark hero sections
- Rounded cards, shadows, KPI tiles, donut charts
- Emoji, icon libraries, toasts, spinners
- A confidence percentage without the reason next to it

### Screenshot loop (after any template change)
`npm run shots` → open every PNG (390 and 1440 px) → write 3 ranked issues against the anchor and BANNED list → fix → re-run → only then report done.

---

## Coding conventions
- Type hints everywhere. `handoff`, `billing`, `matching/rules` and `reports` are pure functions with no database or network.
- All SQL is parameterized. Every state change happens inside an explicit transaction.
- Every bug fix starts with a failing test.
- Commit at every checkpoint, for example `session-3: matching, ledger, crash tests`.

---

## Definition of done (Sunday)
**Engineering**
- [ ] `DESIGN.md` written by Adam, every section APPROVED; at least 4 ADRs committed
- [ ] I1–I8 each have a passing test in CI
- [ ] The crash test kills a real process at each step of posting, not a mock
- [ ] The golden case and its variant pass
- [ ] `eval` on seeds 7, 11 and 23: **0 wrong automatic postings**, and an auto-match rate at or above Adam's DESIGN.md target
- [ ] Live URL works, and visitors can't trigger AI calls
- [ ] Excel export opens cleanly and its total equals the ledger
- [ ] README: demo GIF, architecture diagram, links to DESIGN.md and ADRs, commands, "all data is fictional"

**Simulated testers**
- [ ] Simulated testers T1–T5 (defined in `docs/sessions.md`) each work the same 20 exceptions on the live site
- [ ] Median time per item and error rate reported exactly, labeled "simulated testers"
- [ ] No adoption or usability claim anywhere; the README says no real users tested it
- [ ] At least 3 findings from the tester runs in the retro
- [ ] LinkedIn post drafted with the exact numbers, labeled as simulated

## Boss fight, in this order (only after every box is checked)
1. Per-trip billing as a second contract type
2. A Power BI aging report whose total matches the ledger

## Do NOT build
- Connections to a real bank, NetSuite, Workday or any ERP
- Bus sales, leases, parts or service billing
- Customer emails, dunning letters or a customer portal
- Accounts, passwords or roles (testers get a private link)
- Trained machine-learning models
- AI anywhere except leftover match suggestions
- Taxes, multiple currencies or partial-day rates
- Message brokers, microservices or Kubernetes
