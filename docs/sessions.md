# Tieout — Session plan

> Claude Code: read this at the start of every session, with CLAUDE.md, DESIGN.md, docs/matching.md, docs/tasks.md and every ADR.
> **Precedence when they disagree:** latest ADR > DESIGN.md > docs/tasks.md > this file.
> Stop at every "stop" for Adam to run and check the result.

## Budget: about 20 h, Mon Dec 28, 2026 → Sun Jan 3, 2027
| Session | When | Focus | Hours |
|---|---|---|---|
| 1 | Mon Dec 28 | Plan: Adam writes DESIGN.md, Claude Code reviews it | 4 |
| 2 | Tue Dec 29 | Scaffold: fake month → handoff check → invoices | 4 |
| 3 | Wed Dec 30 | Core: matching, ledger, crash tests | 5 |
| 4 | Thu Dec 31 – Fri Jan 1 | Queue, AI suggestions, aging, scorecard, deploy | 4 |
| Test | Sat Jan 2 | Five simulated testers work 20 exceptions | — |
| 5 | Sun Jan 3 | Fix, README, ship | 3 |

**Wednesday-night gate:** if the golden case doesn't post correctly and survive the crash test, drop AI suggestions first, then follow DESIGN.md §11. Saturday doesn't move.

---

## Session 1 · Mon · Plan · 4 h
**Adam only, first 2.5 h**
1. Read the five simulated testers under "Saturday" and change any that don't fit. No recruiting is needed.
2. Create the repo. Add CLAUDE.md, and save this file as `docs/sessions.md`.
3. Copy DESIGN-template.md to `DESIGN.md` and answer it. Start with §4, §5 and §7.
4. Draft `docs/matching.md` and ADR-0001 to ADR-0004.

**With Claude Code, last 1.5 h.** Checkpoint: every section APPROVED and `docs/tasks.md` approved.

**Prompt #1:**
```
Read docs/sessions.md first, then CLAUDE.md, DESIGN.md, docs/matching.md and every ADR in docs/adr/.

You are in Plan Mode. You are the reviewer, not the architect. Do not propose an architecture, a schema or a file tree of your own, and don't write any code in this session.

Step 1 — Review DESIGN.md section by section, following the "Plan Mode review protocol" in CLAUDE.md exactly:
- One question at a time, at most 3 per round, then wait for my answers.
- Challenge at least one decision in every section by giving me a concrete situation and asking what my design does.
- After I answer, tell me if there's a better way and explain why it's better in that same situation, including what it costs. If my way holds up, say so and why. Don't show me the better way before I've answered.
- Take the sections in this order: §5 Ledger, §4 Matching, §7 Crashes, §6 Data model, then the rest.
- Press hardest on: (a) two genuine payments that look identical, (b) the crash gaps in §7.2, (c) whether my debits and credits are right for every case in §5.2, (d) any way AI output could reach the ledger without a person, (e) whether the scorecard baseline in §8.5 is a fair comparison, (f) whether the five simulated testers can really run on Saturday.
- If I say "I don't know", give 2–3 options with trade-offs and let me pick. Then tell me which one you'd choose and why. I make the final call and write the ADR.
- Mark each section "§N <name>: APPROVED" only when it survives.

Step 2 — Work the golden case in CLAUDE.md by hand using my §5 entries. Show every debit and credit. If the open balance isn't $1,600, or I2 doesn't hold, tell me which entry is wrong and wait.

Step 3 — When every section is approved, draft docs/tasks.md: ordered tasks grouped into Sessions 2–5, each with its DESIGN.md section, an acceptance check and a time estimate. Respect the hours in docs/sessions.md, flag any session that's over, and wait for my approval.

Stop there.
```

---

## Session 2 · Tue · Scaffold · 4 h
**Checkpoint:** one command creates a month, checks it and prints invoices. The same seed gives identical output twice.

**Prompt:**
```
Read docs/sessions.md, CLAUDE.md, DESIGN.md §2 §3 §6, every ADR and docs/tasks.md.

Work through these, stopping after each item for me to run it:
1. Scaffold: pyproject.toml with the pinned versions, ruff and pytest config, docker-compose.yml (postgres:17), .env.example, CI with a Postgres service.
2. Migrations from my §6 CREATE TABLE statements, unchanged. If you think the schema is wrong, explain and wait. Include the database rule that blocks ledger edits (I6) and a test that tries to break it.
3. Generator per §2: seeded, writes trips, a bank file and the answer key. Test: same seed, identical output. Test: matching code can't import or read the answer key.
4. handoff.py per §3, pure, with one test per rule.
5. billing.py: approved trips × contract rate → invoice lines in cents.
6. Golden case fixtures: $88,000 when the log is corrected late, $86,800 when it was right before billing.

Commit: "session-2: generator, handoff check, billing".
```

---

## Session 3 · Wed · Core · 5 h
**Checkpoint:** the golden case posts correctly. I1–I6 pass. `eval` shows 0 wrong automatic postings.

**Prompt:**
```
Read docs/sessions.md, CLAUDE.md, DESIGN.md §4 §5 §7, docs/matching.md, ADR-0001 to ADR-0003 and docs/tasks.md.

Work through these, stopping after each item for me to run it:
1. Ledger posting and reversal per §5. Property tests with hypothesis for I1 and I2.
2. Bank file load per §4.1 and ADR-0001. Tests: same file twice (I3); second copy with one extra payment; two genuine payments that look identical.
3. matching/rules.py implementing docs/matching.md in order. Each match records which rule fired.
4. Posting flow per §7 and ADR-0003.
5. Crash test (I4): run posting as a real subprocess, kill it with SIGKILL at each step listed in §7.2, restart, and assert exactly one posting. No mocks.
6. Double-approval test (I5) with two real connections.
7. eval.py: auto-match rate and wrong-match count per seed (7, 11, 23), grouped by planted error. Add it to CI: it fails on any wrong automatic posting.
8. Run the golden case end to end and show me the ledger rows.

If a rule causes a wrong match, show me the case. I change docs/matching.md, not you.

Commit: "session-3: matching, ledger, crash tests".
```

---

## Session 4 · Thu–Fri · Queue, reports, deploy · 4 h
**Checkpoint:** Adam clears 20 exceptions on the live URL, using only the user guide.

**Prompt:**
```
Read docs/sessions.md, CLAUDE.md, DESIGN.md §8 §9, ADR-0004 and docs/tasks.md.

Work through these, stopping after each item for me to run it:
1. Static spec screens for /queue and /item with hardcoded data. Run the screenshot loop before connecting anything.
2. Queue and item pages per §8.1, with keyboard actions, an edit path and a full decision log.
3. matching/suggest.py: leftovers only, JSON schema output, my discard rules from §4.5, cached results, 300-call limit. Test I7 by feeding it an invented invoice ID, another customer's invoice and amounts that don't add up.
4. /aging and /scorecard per §8.3–§8.5, both read from the ledger. Label the scorecard "simulated month".
5. Excel export with a totals check against the ledger (I8), and a test that customer text starting with "=" stays text.
6. Tester links per §9.2 and time per item per §9.4.
7. Deploy per ADR-0004. List the steps that need my accounts and do the rest. Confirm that the live site has no AI key and can't call the AI.

Commit: "session-4: queue, suggestions, reports, deploy".
```
**Adam only:** write `docs/user-guide.md` (one page) and `docs/process-map.md`.

---

## Saturday · Simulated testers
No real people. Each tester is a script that works the same 20 exceptions on the live site through its own link.

| Tester | Behavior | What it tests |
|---|---|---|
| T1 Careful clerk | Opens all the evidence and decides correctly | The normal path through all 20 items |
| T2 Rubber-stamper | Accepts every AI suggestion unread | The safeguard in DESIGN.md §8.2 |
| T3 Interrupted | Leaves for 20 minutes mid-item, then returns | Time per item, §9.4 |
| T4 Double-clicker | Presses Accept twice and keeps two tabs open | I5: one posting |
| T5 Confused beginner | Edits amounts wrongly, rejects good matches, goes back | Validation, reversals and the decision log |

- Record every step, decision and time, and write down where each tester got stuck or got a wrong result.
- Run `python -m tieout.ledger check` after all five finish.
- Label every result "simulated testers". The times come from the scripts, so they say nothing about how fast a person works.

---

## Session 5 · Sun · Test and ship · 3 h
**Prompt:**
```
Read CLAUDE.md and docs/tasks.md.

1. I'll paste the simulated tester findings and the timing data. Sort each item: bug, unclear guide (I fix it), or design gap (I fix it). Fix nothing until I confirm.
2. Fix the confirmed bugs, each with a failing test first.
3. README: one-line pitch, docs/demo.gif, a Mermaid architecture diagram, 5 bullets on how it works, the invariants table, simulated month results and simulated tester results in separate, labeled tables, a line saying no real users tested it, links to DESIGN.md and the ADRs, commands, known limits, and "all data is fictional".
4. Walk every box in "Definition of done" with evidence: test name, URL or query result. Don't round tester numbers, and label them "simulated testers".

Only if every box is checked, start boss fight #1.

Commit: "session-5: ship".
```
**Adam afterwards:** record `docs/demo.gif` (short payment → approve → aging → kill → restart → ties), post, and send the retro.
