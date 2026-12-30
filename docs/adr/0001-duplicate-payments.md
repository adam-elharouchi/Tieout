# ADR-0001: What makes a payment a duplicate

**Status:** Approved (2026-12-30)
**Design:** §4.1, §4.2
Decisions are Adam's, made in the review chat. At his request, Claude Code drafted this from them, which is an exception to CLAUDE.md.

## Context
The bank can send the same file twice, or send it again with one extra payment. A customer can also really pay the same amount twice on the same day. The first must not count as new cash. The second must, because the bank received both payments.

## Decision
- The bank's transaction reference identifies a payment. Customer, date and amount don't.
- Known reference, same details: skip the line.
- Known reference, different details: hold the line for a person, and don't record it as cash.
- Same customer, date and amount with different references ("twins"): load both and flag both. A person looks before either is matched.
- If the second twin arrives in a later file and the first is already posted, flag only the new one.

## Alternatives
- **Treat the same customer, date and amount as a duplicate.** Rejected: a real second payment would be dropped, and cash received would no longer equal what the bank received.
- **Load twins and match them automatically.** Rejected: if one was sent by mistake, nobody would notice before it was applied.

## Consequences
- Loading the same file twice changes nothing (I3).
- Every real twin costs a person a look, even when both payments are right.
- It relies on the bank never reusing a reference. If a reused one has different details, the line is held. If the details are the same too, a real payment would be skipped.
