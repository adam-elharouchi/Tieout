# ADR-0002: When a match may post without a person

**Status:** Approved (2026-12-30)
**Design:** §1.3, §4.4, `docs/matching.md`
Decisions are Adam's, made in the review chat. At his request, Claude Code drafted this from them, which is an exception to CLAUDE.md.

## Context
Posting automatically saves the clerk time. But if one customer's payment lands on another customer's invoice, every total still ties, and nothing flags it until a customer complains. That's the mistake that would make a team stop using Tieout.

## Decision
A match posts by itself only when all of these are true (rule 1):
1. The payment names an open invoice.
2. The amount equals that invoice's open balance.
3. The payer name is a known name for that invoice's customer.
4. The customer has no other open invoice for the same amount.
5. The payment isn't flagged as a twin.

Everything else goes to a person, with or without a suggestion. The AI can only suggest (I7).

Target: at least 70% of payments post automatically, with 0 wrong.

## Alternatives
- **Accept near-miss payer names, such as a typo.** Rejected: two customers can have similar names, and a wrong guess is the hardest mistake to notice.
- **Post when the amount fits exactly one invoice, with no invoice number.** Rejected: the amount can match by chance. It's a suggestion instead (rule 3).
- **Let the AI post when it's confident.** Rejected: its answer isn't proof, and nobody would have checked it.

## Consequences
- Even a small typo in a payer's name costs a person a look.
- Rule 1 can still be wrong. A customer can pay a bill that hasn't been sent yet, but type an older invoice's number for the same amount.
- `eval` counts wrong automatic postings on seeds 7, 11 and 23, and CI fails if there's even one.
