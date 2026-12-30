# ADR-0003: One transaction, no outbox

**Status:** Approved (2026-12-30)
**Design:** §7
Decisions are Adam's, made in the review chat. At his request, Claude Code drafted this from them, which is an exception to CLAUDE.md.

## Context
Accepting a match saves a decision, moves money from Unapplied Cash to Accounts Receivable, sometimes posts a credit, and marks the payment done. The process can die between any two of those steps, and each payment must still post exactly once (I4).

## Decision
- An accept is one database transaction: everything is saved, or nothing is.
- There's no outbox. An accept sends no email and calls no other system, so nothing is left to do after the save.
- The database allows one decision per item and round. Pressing Accept again shows the existing result.
- Each automatic match, and each payment in a bank file, gets its own transaction.

## Alternatives
- **An outbox:** save the decision first, and let a worker post it later. Rejected: it adds a worker, which the free host doesn't have, and a time when an item is approved but not posted.
- **One transaction for a whole run.** Rejected: a crash at match 40 of 70 would undo the first 40.

## Consequences
- No half-posted state can exist, so there's no repair screen or override button.
- After a crash in the middle of an accept, the person has to press Accept again.
- A bank file can be partly loaded, so every page shows "30 of 51 loaded", and nothing from that file posts until it's complete.
- If Tieout ever sends an email or calls another system, this decision has to be reopened.
