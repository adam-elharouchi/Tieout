# Tieout — Design

> **Author:** Adam El Harouchi · **Reviewer:** Claude Code (Plan Mode) · **Status:** DRAFT
>
> Copy this to `DESIGN.md` and write every answer yourself. Bullets are fine; vague answers are not. Every "it depends" needs a number or a decision.
> A section is finished when the reviewer marks it `APPROVED`.

---

## Known constraints (facts, not decisions)
| Constraint | Fact |
|---|---|
| Data | Fictional only. The company is Larkfield Transit |
| Billing | One contract type: a daily rate per route |
| Money | Integer cents |
| Render free web service | Sleeps after 15 minutes idle, takes about 1 minute to wake, and loses local files. No free background workers |
| Render free Postgres | Expires 30 days after creation |
| AI | `claude-haiku-5-5`: $0.10 per million input tokens, $0.50 per million output (prompts up to 100,000 tokens) |
| Budget | ≤ $5 for the week |
| Time | About 20 h. Testers Saturday Jan 2; shipped Sunday Jan 3, 2027 |

---

## §1 Users and proof · Status: ☐
1. Who works the exception queue, and what are they trying to finish by the end of the day?
2. Name your 5 testers. When will each one do it?
3. What single mistake by Tieout would make an accounts receivable team stop using it?
4. Which numbers prove it worked? Separate the simulated ones from the real ones.

## §2 The fake month · Status: ☐
1. How many operating companies, customers, routes, trips and payments? Why that size?
2. List your planted errors, at least 8. For each: how often it happens, and which part of the system should catch it.
   Start from: missing trip field, duplicate trip, late log correction, short payment, one payment for many invoices, missing remittance, wrong customer name, overpayment.
3. How is the answer key stored so that matching can't read it?
4. What stays identical when you rerun the same seed?

## §3 Handoff check · Status: ☐
1. Write each rule as pass, hold or reject. What does the person in Operations see when a trip is held?
2. Does one bad trip hold the whole invoice, or only its own line? → ADR
3. Operations corrects the log **after** the invoice goes out. What happens next, step by step?

## §4 Bank file and matching · Status: ☐
1. **The same bank file arrives twice, and the second copy has one extra payment. What should the system do?** What identifies a file, and what identifies a payment?
2. Two real payments have the same customer, date and amount. How do you avoid treating the second as a duplicate? → ADR
3. Write your matching rules in order in `docs/matching.md`. For each: what it needs, and one case it would get wrong.
4. When may a match post without a person? State the exact rule and your auto-match target. → ADR
5. What does the AI receive, what must it return, and what makes you throw its answer away?

## §5 Ledger · Status: ☐
1. List your accounts. Is unapplied cash an asset or a liability, and why?
2. Write the debits and credits for: invoice, full payment, short payment, credit memo, overpayment, and a payment nobody can identify.
3. A posting was wrong. Show the exact rows that fix it.
4. How does the **database** stop someone from editing a ledger row?
5. Is a customer's balance stored or calculated? What could go wrong with your choice?

## §6 Data model · Status: ☐
1. Write the `CREATE TABLE` statements.
2. Which constraints enforce I1, I3, I5 and I6? Which rules can't a constraint enforce?
3. Draw the states a payment moves through. Which moves are illegal?

## §7 Posting and crashes · Status: ☐
1. List every step from "approved" to "aging updated". Mark where each transaction starts and ends.
2. The process dies between each pair of steps. For each gap: what's in the database, and what happens on restart?
3. Do you need an outbox table here, or is one transaction enough? Defend it. → ADR
4. Two people press Accept at the same moment. What does the second person see?

## §8 Review queue, aging and scorecard · Status: ☐
1. What evidence must be on screen before someone can approve responsibly?
2. How do you stop people from accepting every AI suggestion without reading it?
3. What date does aging count from: trip, invoice or due date? When does an account get its nearing-60-days flag?
4. Define each scorecard measure as a formula: cycle time, rework, exceptions, data completeness, billing corrections, adoption.
5. What exactly does the baseline run skip? Is that comparison fair, and what would a sceptical finance director say?

## §9 Hosting and testers · Status: ☐
1. Where do the web app and database run? → ADR
2. Five testers use the same site. How does each get their own copy of the 20 exceptions without logins?
3. Where does background work run when the free host has no worker?
4. How do you record time per item, and what if someone takes a phone call halfway through?

## §10 Failure modes · Status: ☐
At least 6 rows.

| Failure | How you detect it | What the user sees | Recovery |
|---|---|---|---|
| | | | |

## §11 Cut list · Status: ☐
Wednesday night, the golden case doesn't post correctly. What gets cut, in what order? Saturday's testers don't move.

---

### ADRs expected (use `week-02-redline-live/adr-template.md`)
| # | Decision |
|---|---|
| 0001 | What makes a payment a duplicate (§4) |
| 0002 | When a match may post without a person (§4) |
| 0003 | Outbox or single transaction (§7) |
| 0004 | Hosting and tester isolation (§9) |
| 0005 | Hold the line or the whole invoice (§3), optional |
