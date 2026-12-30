# Matching rules

Decisions are Adam's, made in the review chat and copied in by Claude Code. See DESIGN.md §4.
The first rule that fits wins. Every match records which rule fired. Only rule 1 posts without a person.

| # | Needs | Does | A case it would get wrong |
|---|---|---|---|
| 1 | Open invoice number, exact open balance, known payer name, no other open invoice of that customer for the same amount, not flagged as a twin | Posts | The customer is paying a bill that hasn't been sent yet, but types September's number, and both are for the same amount |
| 2 | Open invoice number with the amount short or over, or a cancelled invoice's number, and a known payer name | Suggests the match. If short, also suggests a credit for missed days in the trip log × daily rate that haven't been credited already. If the invoice was cancelled and reissued, suggests its replacement | The trip log is wrong and gets corrected later, so the credit is too big or too small |
| 3 | Known customer, amount equals exactly one open invoice | Suggests that invoice | Alder pays $15,770 toward next month, and it happens to equal an open invoice it's disputing |
| 4 | Known customer, several open invoices add up to the exact amount | Suggests the set. If two or more sets fit, shows each with nothing preselected | The sum fits by chance, and the customer meant other invoices |
| 5 | Known customer, rules 1–4 found nothing | AI suggests, under the limits in DESIGN.md §4.5 | The note is vague and the AI reads it wrongly |
| 6 | Anything left, including unknown payers | Goes to a person with no suggestion | None: it makes no guess |

A payment flagged as a twin can still get a suggestion, but never posts by itself.

**Right number and right amount, but rule 1 can't post it.** Rule 2 handles these too:
- **A twin:** suggests the invoice its note names, with a warning about the other payment.
- **Another open invoice of that customer is for the same amount:** shows each of those invoices with nothing preselected, and says which one the note names. The customer may have typed the wrong month.

If a payment names one customer's invoice but carries another customer's name, it skips rules 3 to 5 and goes straight to rule 6. The person sees the named invoice and the payer name, with no suggestion.
