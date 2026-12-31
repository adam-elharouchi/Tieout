# ADR-0004: Render and Neon, one copy per tester

**Status:** Approved (2026-12-30)
**Design:** §9
Decisions are Adam's, made in the review chat. At his request, Claude Code drafted this from them, which is an exception to CLAUDE.md.

## Context
The site has to be live for the simulated testers on Saturday, January 2, 2027, and still open for a recruiter in February. It has to cost $0 and have no passwords. Testers can't share a month, because one tester's decision would change what the next one sees, and ledger rows can't be deleted afterward.

## Decision
- The web app runs on Render's free plan and the database on Neon's free plan, both in Virginia.
- The live site follows `main`, so only merged work that passed CI goes live.
- The site gets one secret, the app's database login. It never gets the owner login, the answer key login or the AI key.
- Each tester gets their own copy of the same month behind a long random link.
- Visitors see a finished, read-only month. "Try it" hands out one of 20 copies made in advance.
- A GitHub Actions job, started by hand, makes the copies. It holds the owner login as a GitHub secret.
- **The job prints the tester links.** The repo is public, so anyone reading the job's output can open them.

## Alternatives
- **Render's own free database.** Rejected: it expires after 30 days, before February.
- **One copy per visit.** Rejected: at a measured 3.5 MB each, about 280 visits would fill Neon's 1 GB.
- **Making tester copies on Adam's Mac,** so the links are never public. Claude Code recommended this. Rejected: the Mac would need the live owner login.

## Consequences
- The first visit after a quiet spell takes about a minute. The README says so.
- A stranger could open a printed link and change a tester's copy. It would affect only that copy, but it might not be noticed. A spoiled run starts over with a new copy and is reported (§9.5).
- Topping up the visitor copies is a manual job. When none are left, visitors still have the read-only month.
- Neon allows 100 compute hours a month, so Render's health check opens a plain file and never the database.
