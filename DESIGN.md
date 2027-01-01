# Tieout — Design

> **Author:** Adam El Harouchi · **Reviewer:** Claude Code (Plan Mode) · **Status:** every section APPROVED (2026-12-30)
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
| Neon free Postgres | 1 GB per project, 100 compute hours a month, sleeps after 5 minutes idle (checked 2026-12-30) |
| AI | `gemini-3.5-flash-lite`: has a free tier, where Google may use what's sent to improve its products. Paid: $0.30 per million input tokens, $2.50 per million output, thinking included (checked 2026-12-30) |
| Budget | ≤ $5 for the week |
| Time | About 20 h. Testers Saturday Jan 2; shipped Sunday Jan 3, 2027 |

---

## §1 Users and proof · Status: APPROVED (2026-12-30)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Who works the queue.** An accounts receivable clerk. By 5 p.m., every item in the queue has a decision from that day. Reject counts as a decision and leaves the payment in the queue (§6.3), so nobody has to guess who sent $23,136.48 with no name and no note. The queue shows which items were already looked at, by whom and when.

**2. Testers.** T1–T5, defined in `docs/sessions.md`. They're scripts, not people, and they run on Saturday, January 2, 2027. There are no real users.

**3. The mistake that would end it.** Applying one customer's payment to another customer's invoice without a person. Received still equals applied plus unapplied and every total ties, so nothing flags it until a customer complains. That's why only rule 1 posts by itself, and why the target is 0 wrong.

**4. Proof**

| Number | Where it comes from |
|---|---|
| Wrong automatic postings: 0 | `eval` on seeds 7, 11 and 23, checked against the answer key |
| Payments posted without a person: at least 70% | The same `eval` runs, simulated months |
| Drop in exceptions, against both baselines | Scorecard, simulated month (§8.5) |
| One posting per payment after a crash at any step | The crash test, which kills a real process (I4) |

- The first, second and fourth are targets until Session 3 measures them, and the third until Session 4.
- Nothing here comes from real users. Tester times and error rates are reported separately, labeled "simulated testers".

## §2 The fake month · Status: APPROVED (2026-12-29)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Size**

| What | How many |
|---|---|
| Operating companies | 3, as a label on each customer. There is one ledger |
| Customers | 35 |
| Invoices | About 110 regular ones, about 3 for each customer. Each covers one school's routes for the month, and every route names its school. About 30 small extra ones bill the fixed trips |
| Trips | About 8,800 |
| Payments | 100 |

100 payments leave room around the testers' 20 exceptions, and the month is still small enough to inspect. A few unpaid September invoices are included, so the wrong-month mistake has something to hit.

**2. Planted errors**

| Error | How often | What should catch it |
|---|---|---|
| Short payment (one is the golden case) | 4 payments | Rule 2 |
| Overpayment | 3 payments | Rule 2 |
| No note | 4 payments | Rule 3 |
| One payment for several invoices | 4 payments | Rule 4 |
| Vague note | 2 payments | Rule 5, the AI |
| Unknown payer | 1 payment | Rule 6, a person |
| Wrong payer name | 3 payments | Rule 1's name check |
| Wrong month typed | 2 payments | Rule 1's same-amount check |
| Twin payments | 2 payments, one pair | The twin flag (§4.2) |
| Second copy of the bank file, with one new payment | 1 file | The bank reference (§4.1) |
| Bad trip: missing field, duplicate, unknown route or date outside the month | 1% of trips, about 88 | The handoff check (§3.1) |
| Log corrected after the invoice went out | 6 invoices: 3 reissued, 3 credited, including the golden case | The correction item (§3.3) |

25 of the 100 payments need a person, so the best possible automatic rate is 75% against the 70% target. The testers work 20 of those 25.

**Held trips all get settled.** After the payments are in, Operations fixes every held trip and rejects the duplicate copies. The fixed trips go on one extra invoice per customer, which is still unpaid at month end.

**3. Answer key.** Kept in the same database in its own schema. Only eval's database user can read it. The app's database user, which matching and the AI step run as, has no access, and a test proves it's refused.

**4. Same seed, same month.** The trips, bank file and answer key are identical byte for byte. The generator uses no clock and no unseeded randomness.

## §3 Handoff check · Status: APPROVED (2026-12-29)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Checks**

| Result | When |
|---|---|
| Pass | Every field is filled in, the route is known, the date is in the month, and the trip is marked as ran |
| Hold | A field is missing, the route is unknown, the date is outside the month, or it's a second copy of a trip |
| Not billed | The trip is marked as missed |
| Reject | Only when Operations says a held trip isn't real. Never automatic |

- Operations sees each held trip with the check it failed and what to fix.
- **Duplicates:** two identical trips on one route and day are billed once. The first is billed, and the second is held until Operations says whether it was meant for another day or route.

**2. One bad trip holds only its own line.** If 4 of 214 trips fail, the other 210 are billed on time. Once the 4 are fixed, they go on a second invoice. An invoice never changes after it's sent. → ADR-0005

**3. The log is corrected after the invoice went out**
1. The correction is saved beside the original trip: what changed, when, why and by whom. The original is never overwritten.
2. An item goes in the queue showing the corrected trips, the old amount and the new amount. Nothing posts until a person approves it. If a waiting payment's suggestion already includes the credit, only the payment is in the queue. The correction gets its own item if that payment is decided without the credit.
3. **No payment has arrived for the invoice:** it's cancelled and reissued. Alder's $15,770 invoice is reversed, and a new one goes out for $13,695.
4. **A payment naming the invoice has arrived, even a short one still in the queue:** the invoice stays and gets a credit. This is the golden case.
5. A payment that names a cancelled invoice goes to a person, with the replacement as the suggestion. If Alder pays $15,770, then $13,695 is applied and $2,075 stays unapplied.

**No trip is credited twice.** A fixed rule warns the person ("These 5 days were already credited, $2,075"), and the database refuses a second credit for the same trip.

**If the invoice was already paid in full,** the credit would push the customer's balance below zero. To match §5, the extra cash moves back to Unapplied Cash in the same transaction: debit Accounts Receivable $2,075, credit Unapplied Cash $2,075.

## §4 Bank file and matching · Status: APPROVED (2026-12-29)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Repeat files.** A file is recognized by its contents, so loading the same file again after a crash resumes it (§7). A payment is identified by the bank's transaction reference, and each line is checked on its own.
- Reference already loaded, same details: skip the line. If Monday's 50 payments arrive again on Tuesday with one new $16,660 payment, only the new one loads.
- Reference already loaded, different details (say $16,060 instead of $16,660): hold that line for a person, don't record it as cash, and load the other new lines.

**2. Twin payments.** Two payments with the same customer, date and amount but different references are both real cash. Load both and flag both: a person must look before either is matched. If the twin arrives in a later file and the first is already posted, flag only the new one and leave the first posting alone. → ADR-0001

**3. Matching rules.** In order, in `docs/matching.md`. The first rule that fits wins, and the match records which rule fired. A payment with the right number and amount that can't post by itself, because it's a twin or another open invoice is for the same amount, gets a suggestion from rule 2, not the AI.

**4. Posting without a person.** Only when all of these are true: the payment names an open invoice, the amount equals that invoice's open balance, the payer name is a known name for that invoice's customer, the customer has no other open invoice for the same amount, and the payment isn't flagged as a twin. A near-miss name, even a typo, goes to a person. Target: at least 70% of payments post automatically, with 0 wrong. → ADR-0002

**5. AI**
- **When:** only after every fixed rule fails to post or suggest anything.
- **Receives:** the payment, its note, and that customer's open invoices. If the customer is unknown, the AI isn't called and a person handles it. The same goes for a payment that names one customer's invoice but carries another customer's name.
- **Returns:** invoice numbers, the amount for each, and a short reason quoting the words in the note it relied on.
- **When a check fails:** drop the invalid invoices, then search that customer's other open invoices for the remaining amount.
  - One set brings the total to the exact payment: show the completed suggestion.
  - Two or more sets do: show each one, with nothing preselected.
  - None does: discard the whole answer. The person sees no suggestion.
- **A false quote is a failed check.** If the reason quotes words that aren't in the note, discard the whole answer, even when the invoices are real and the amounts add up. The AI can choose partial amounts, so almost any split reaches the total, and the note is the only evidence for the right one.
- The AI never works out credits. A fixed rule does that from the trip log.

## §5 Ledger · Status: APPROVED (2026-12-29)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Accounts**

| Account | Type | Used for |
|---|---|---|
| Cash | Asset | Money in the bank |
| Accounts Receivable | Asset | What customers owe |
| Unapplied Cash | Liability | Money received but not yet applied to an invoice |
| Route Revenue | Revenue | Billed trips |
| Billing Credits | Against revenue | Credit memos only |

Unapplied cash is a liability: until it's applied, Larkfield may have to return it or use it on an invoice.

**2. Entries.** Every payment lands in Unapplied Cash first and moves to Accounts Receivable when its match is approved.

| Case | Debit | Credit |
|---|---|---|
| Invoice, $128,700 | Accounts Receivable $128,700 | Route Revenue $128,700 |
| Full payment lands, $128,700 | Cash $128,700 | Unapplied Cash $128,700 |
| Its match is approved | Unapplied Cash $128,700 | Accounts Receivable $128,700 |
| Short payment lands, $45,800 on a $47,520 invoice | Cash $45,800 | Unapplied Cash $45,800 |
| Its match is approved; $1,720 stays open | Unapplied Cash $45,800 | Accounts Receivable $45,800 |
| Credit memo, 2 missed days × $440; $840 stays open | Billing Credits $880 | Accounts Receivable $880 |
| Overpayment lands, $25,975 on a $24,780 invoice | Cash $25,975 | Unapplied Cash $25,975 |
| Its match is approved; $1,195 stays unapplied under the customer's name | Unapplied Cash $24,780 | Accounts Receivable $24,780 |
| Unidentified payment lands, $23,136.48, no customer | Cash $23,136.48 | Unapplied Cash $23,136.48 |

- A credit memo covers only what the trip log proves.
- A leftover credit can be suggested against the customer's next invoice, but a person approves using it. Then: debit Unapplied Cash, credit Accounts Receivable.

**3. Fixing a wrong posting.** Reverse and repost. Copper's $128,700 was applied to Dunmere by mistake:

| Row | Debit | Credit |
|---|---|---|
| Original (wrong, stays) | Unapplied Cash $128,700 | Accounts Receivable, Dunmere $128,700 |
| Reversal | Accounts Receivable, Dunmere $128,700 | Unapplied Cash $128,700 |
| Repost | Unapplied Cash $128,700 | Accounts Receivable, Copper $128,700 |

**4. Blocking edits.** Both: the app's database user can't update or delete ledger rows, and a trigger raises an error on any update or delete.

**5. Balances.** Calculated from the ledger rows every time, never stored, so they can't drift from the ledger. The cost is slower pages if the ledger gets very large.

## §6 Data model · Status: APPROVED (2026-12-29)
Decisions are Adam's, made in the review chat. At his request, Claude Code drafted the SQL from them, which is an exception to CLAUDE.md.

**Decisions**
- A ledger entry says what happened and why, and its lines hold the accounts and amounts.
- Only the ledger lines record how a payment is split across invoices.
- A match and its credit are two entries, so one can be reversed without the other.
- A database rule allows one decision per item and round. The round goes up after every decision, so a rejected payment can still be matched by hand.
- An accept locks the invoice and checks its open balance again. If it's already paid, the accept is refused and the payment stays in the queue.
- Each tester's rows carry a copy ID.

**1. Tables.** A decision belongs to a queue item, which is either a payment or a correction to a sent invoice (§3).

```sql
-- Every table carries copy_id, and every link includes it, so one tester's rows can't point at another's.
CREATE TABLE copies (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name        text NOT NULL UNIQUE,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE customers (
  copy_id  bigint NOT NULL REFERENCES copies,
  id       text   NOT NULL,
  name     text   NOT NULL,
  company  text   NOT NULL,                 -- a label for filtering; there is one ledger
  PRIMARY KEY (copy_id, id)
);

-- Payer names the bank may use. A name belongs to one customer only.
CREATE TABLE customer_names (
  copy_id      bigint NOT NULL,
  payer_name   text   NOT NULL,
  customer_id  text   NOT NULL,
  PRIMARY KEY (copy_id, payer_name),
  FOREIGN KEY (copy_id, customer_id) REFERENCES customers
);

CREATE TABLE routes (
  copy_id           bigint NOT NULL,
  id                text   NOT NULL,
  customer_id       text   NOT NULL,
  school            text   NOT NULL,          -- billing makes one invoice per customer and school
  daily_rate_cents  bigint NOT NULL CHECK (daily_rate_cents > 0),
  PRIMARY KEY (copy_id, id),
  FOREIGN KEY (copy_id, customer_id) REFERENCES customers
);

-- No total here: it comes from the ledger.
CREATE TABLE invoices (
  copy_id       bigint NOT NULL,
  id            text   NOT NULL,
  customer_id   text   NOT NULL,
  invoice_date  date   NOT NULL,
  replaces_id   text,                       -- set when this invoice replaces a cancelled one
  created_in    xid8   NOT NULL DEFAULT pg_current_xact_id(),   -- lines must join in this transaction
  PRIMARY KEY (copy_id, id),
  UNIQUE (copy_id, id, customer_id),
  UNIQUE (copy_id, replaces_id),            -- an invoice is replaced once
  CHECK (replaces_id <> id),
  FOREIGN KEY (copy_id, customer_id) REFERENCES customers,
  FOREIGN KEY (copy_id, replaces_id, customer_id) REFERENCES invoices (copy_id, id, customer_id)
);

-- The trip log exactly as it arrived, blanks and duplicates included. Never changed.
CREATE TABLE trips (
  copy_id       bigint NOT NULL REFERENCES copies,
  id            text   NOT NULL,
  route_id      text,                       -- no link to routes, so an unknown route can be loaded and held
  bus_id        text,
  service_date  date,
  status        text   CHECK (status IN ('ran', 'missed')),
  PRIMARY KEY (copy_id, id)
);

-- What Operations changed. The latest filled-in value wins; the original stays in trips.
CREATE TABLE trip_corrections (
  copy_id        bigint NOT NULL,
  trip_id        text   NOT NULL,
  correction_no  int    NOT NULL CHECK (correction_no > 0),
  route_id       text,
  bus_id         text,
  service_date   date,
  status         text   CHECK (status IN ('ran', 'missed', 'not_real')),  -- not_real rejects a held trip
  reason         text   NOT NULL CHECK (reason <> ''),
  corrected_by   text   NOT NULL,
  corrected_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (copy_id, trip_id, correction_no),
  CHECK (num_nonnulls(route_id, bus_id, service_date, status) > 0),
  FOREIGN KEY (copy_id, trip_id) REFERENCES trips,
  FOREIGN KEY (copy_id, route_id) REFERENCES routes
);

CREATE TABLE invoice_lines (
  copy_id       bigint NOT NULL,
  invoice_id    text   NOT NULL,
  trip_id       text   NOT NULL,
  route_id      text   NOT NULL,
  service_date  date   NOT NULL,
  amount_cents  bigint NOT NULL CHECK (amount_cents > 0),
  PRIMARY KEY (copy_id, invoice_id, trip_id),
  UNIQUE (copy_id, invoice_id, route_id, service_date),   -- a daily rate is billed once a day
  FOREIGN KEY (copy_id, invoice_id) REFERENCES invoices,
  FOREIGN KEY (copy_id, trip_id) REFERENCES trips,
  FOREIGN KEY (copy_id, route_id) REFERENCES routes
);

-- Saved before any line, so "30 of 51 loaded" can be shown after a crash.
CREATE TABLE bank_files (
  copy_id         bigint NOT NULL REFERENCES copies,
  id              bigint GENERATED ALWAYS AS IDENTITY,
  content_sha256  text   NOT NULL,
  expected_lines  int    NOT NULL CHECK (expected_lines > 0),
  PRIMARY KEY (copy_id, id),
  UNIQUE (copy_id, content_sha256)          -- loading the same file again resumes it
);

-- One row for every line read, including repeats and held lines.
CREATE TABLE bank_lines (
  copy_id       bigint NOT NULL,
  file_id       bigint NOT NULL,
  line_no       int    NOT NULL CHECK (line_no > 0),
  bank_ref      text   NOT NULL,
  payer_name    text   NOT NULL DEFAULT '',
  paid_on       date   NOT NULL,
  amount_cents  bigint NOT NULL CHECK (amount_cents > 0),
  note          text   NOT NULL DEFAULT '',
  outcome       text   NOT NULL CHECK (outcome IN ('loaded', 'repeat', 'held')),
  PRIMARY KEY (copy_id, file_id, line_no),
  FOREIGN KEY (copy_id, file_id) REFERENCES bank_files
);

-- Anything that may need a decision: a payment, or a correction to a sent invoice.
CREATE TABLE items (
  copy_id  bigint NOT NULL REFERENCES copies,
  id       bigint GENERATED ALWAYS AS IDENTITY,
  kind     text   NOT NULL CHECK (kind IN ('payment', 'correction')),
  state    text   NOT NULL DEFAULT 'open'
           CHECK (state IN ('open', 'queue', 'posted', 'reopened')),
  round    int    NOT NULL DEFAULT 1 CHECK (round > 0),   -- goes up after every decision
  PRIMARY KEY (copy_id, id)
);

CREATE TABLE payments (
  copy_id      bigint  NOT NULL,
  item_id      bigint  NOT NULL,
  bank_ref     text    NOT NULL,
  file_id      bigint  NOT NULL,
  line_no      int     NOT NULL,
  customer_id  text,                        -- empty when nobody can identify the payer
  is_twin      boolean NOT NULL DEFAULT false,
  PRIMARY KEY (copy_id, item_id),
  UNIQUE (copy_id, bank_ref),               -- I3
  FOREIGN KEY (copy_id, item_id) REFERENCES items,
  FOREIGN KEY (copy_id, file_id, line_no) REFERENCES bank_lines,
  FOREIGN KEY (copy_id, customer_id) REFERENCES customers
);

-- A log correction that changes a sent invoice: reissue if unpaid, credit if a payment has arrived.
CREATE TABLE invoice_corrections (
  copy_id     bigint NOT NULL,
  item_id     bigint NOT NULL,
  invoice_id  text   NOT NULL,
  action      text   NOT NULL CHECK (action IN ('reissue', 'credit')),
  PRIMARY KEY (copy_id, item_id),
  UNIQUE (copy_id, item_id, invoice_id),
  FOREIGN KEY (copy_id, item_id) REFERENCES items,
  FOREIGN KEY (copy_id, invoice_id) REFERENCES invoices
);

-- The corrected trips the person sees before approving.
CREATE TABLE invoice_correction_trips (
  copy_id     bigint NOT NULL,
  item_id     bigint NOT NULL,
  invoice_id  text   NOT NULL,
  trip_id     text   NOT NULL,
  PRIMARY KEY (copy_id, item_id, trip_id),
  FOREIGN KEY (copy_id, item_id, invoice_id) REFERENCES invoice_corrections (copy_id, item_id, invoice_id),
  FOREIGN KEY (copy_id, invoice_id, trip_id) REFERENCES invoice_lines
);

-- Two sets that both fit are two suggestions for one payment. Only payments get these.
CREATE TABLE suggestions (
  copy_id     bigint NOT NULL,
  id          bigint GENERATED ALWAYS AS IDENTITY,
  item_id     bigint NOT NULL,
  rule_no     int    NOT NULL CHECK (rule_no BETWEEN 2 AND 5),  -- 5 is the AI
  reason      text   NOT NULL CHECK (reason <> ''),
  PRIMARY KEY (copy_id, id),
  FOREIGN KEY (copy_id, item_id) REFERENCES items
);

CREATE TABLE suggestion_lines (
  copy_id        bigint NOT NULL,
  suggestion_id  bigint NOT NULL,
  invoice_id     text   NOT NULL,
  amount_cents   bigint NOT NULL CHECK (amount_cents > 0),
  credit_cents   bigint NOT NULL DEFAULT 0 CHECK (credit_cents >= 0),
  PRIMARY KEY (copy_id, suggestion_id, invoice_id),
  FOREIGN KEY (copy_id, suggestion_id) REFERENCES suggestions,
  FOREIGN KEY (copy_id, invoice_id) REFERENCES invoices
);

-- The decision log. The primary key is the "one decision per round" rule (I5).
CREATE TABLE decisions (
  copy_id     bigint NOT NULL,
  item_id     bigint NOT NULL,
  round       int    NOT NULL CHECK (round > 0),
  kind        text   NOT NULL CHECK (kind IN ('accept', 'reject', 'disagree', 'keep', 'reverse')),
  decided_by  text   NOT NULL,              -- 'auto' when rule 1 posts by itself
  rule_no     int    CHECK (rule_no BETWEEN 1 AND 6),
  decided_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (copy_id, item_id, round),
  FOREIGN KEY (copy_id, item_id) REFERENCES items
);

CREATE TABLE ledger_entries (
  copy_id            bigint NOT NULL REFERENCES copies,
  id                 bigint GENERATED ALWAYS AS IDENTITY,
  kind               text   NOT NULL CHECK (kind IN ('invoice', 'cash', 'match', 'credit', 'unapply', 'reversal')),
  invoice_id         text,
  item_id            bigint,
  round              int,
  reverses_entry_id  bigint,
  reason             text   NOT NULL CHECK (reason <> ''),
  posted_at          timestamptz NOT NULL DEFAULT now(),
  created_in         xid8 NOT NULL DEFAULT pg_current_xact_id(),   -- lines must join in this transaction
  PRIMARY KEY (copy_id, id),
  UNIQUE (copy_id, reverses_entry_id),      -- an entry can be reversed once
  FOREIGN KEY (copy_id, invoice_id) REFERENCES invoices,
  FOREIGN KEY (copy_id, item_id) REFERENCES items,
  FOREIGN KEY (copy_id, item_id, round) REFERENCES decisions,
  FOREIGN KEY (copy_id, reverses_entry_id) REFERENCES ledger_entries,
  CHECK (kind <> 'invoice' OR invoice_id IS NOT NULL),
  CHECK (kind <> 'cash' OR item_id IS NOT NULL),
  CHECK (kind NOT IN ('match', 'credit', 'unapply') OR (item_id IS NOT NULL AND round IS NOT NULL)),
  CHECK ((kind = 'reversal') = (reverses_entry_id IS NOT NULL))
);
CREATE UNIQUE INDEX one_entry_per_invoice ON ledger_entries (copy_id, invoice_id) WHERE kind = 'invoice';
CREATE UNIQUE INDEX one_cash_entry_per_payment ON ledger_entries (copy_id, item_id) WHERE kind = 'cash';
CREATE UNIQUE INDEX one_posting_per_decision ON ledger_entries (copy_id, item_id, round, kind)
  WHERE kind IN ('match', 'credit', 'unapply');        -- I4, I5

CREATE TABLE ledger_lines (
  copy_id       bigint NOT NULL,
  entry_id      bigint NOT NULL,
  line_no       int    NOT NULL,
  account       text   NOT NULL CHECK (account IN
                ('cash', 'accounts_receivable', 'unapplied_cash', 'route_revenue', 'billing_credits')),
  customer_id   text,
  invoice_id    text,
  debit_cents   bigint NOT NULL DEFAULT 0 CHECK (debit_cents >= 0),
  credit_cents  bigint NOT NULL DEFAULT 0 CHECK (credit_cents >= 0),
  PRIMARY KEY (copy_id, entry_id, line_no),
  CHECK ((debit_cents > 0) <> (credit_cents > 0)),
  CHECK (account <> 'accounts_receivable' OR (customer_id IS NOT NULL AND invoice_id IS NOT NULL)),
  FOREIGN KEY (copy_id, entry_id) REFERENCES ledger_entries,
  FOREIGN KEY (copy_id, customer_id) REFERENCES customers,
  FOREIGN KEY (copy_id, invoice_id, customer_id) REFERENCES invoices (copy_id, id, customer_id)
);

-- One credit per trip. Reversing the credit releases the trip.
CREATE TABLE credited_trips (
  copy_id               bigint NOT NULL,
  entry_id              bigint NOT NULL,
  invoice_id            text   NOT NULL,
  trip_id               text   NOT NULL,
  released_by_entry_id  bigint,
  PRIMARY KEY (copy_id, entry_id, trip_id),
  FOREIGN KEY (copy_id, entry_id) REFERENCES ledger_entries,
  FOREIGN KEY (copy_id, released_by_entry_id) REFERENCES ledger_entries,
  FOREIGN KEY (copy_id, invoice_id, trip_id) REFERENCES invoice_lines
);
CREATE UNIQUE INDEX one_credit_per_trip ON credited_trips (copy_id, trip_id)
  WHERE released_by_entry_id IS NULL;

-- I1: checked at commit, once all the lines are in.
CREATE FUNCTION check_entry_balances() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  entry bigint;
  n int;
  diff numeric;
BEGIN
  IF TG_TABLE_NAME = 'ledger_entries' THEN entry := NEW.id; ELSE entry := NEW.entry_id; END IF;
  SELECT count(*), COALESCE(sum(debit_cents) - sum(credit_cents), 0) INTO n, diff
    FROM ledger_lines WHERE copy_id = NEW.copy_id AND entry_id = entry;
  IF n < 2 OR diff <> 0 THEN
    RAISE EXCEPTION 'ledger entry % does not balance: % lines, off by % cents', entry, n, diff;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER entry_balances AFTER INSERT ON ledger_entries
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_entry_balances();
CREATE CONSTRAINT TRIGGER lines_balance AFTER INSERT ON ledger_lines
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_entry_balances();

-- I6: no edits, deletes or truncates.
CREATE FUNCTION refuse_ledger_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'ledger rows are never changed: post a reversal instead';
END $$;
CREATE TRIGGER entries_locked BEFORE UPDATE OR DELETE OR TRUNCATE ON ledger_entries
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_ledger_change();
CREATE TRIGGER lines_locked BEFORE UPDATE OR DELETE OR TRUNCATE ON ledger_lines
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_ledger_change();

-- A posted entry or a sent invoice gains no lines later.
CREATE FUNCTION check_line_is_on_time() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  parent xid8;
BEGIN
  IF TG_TABLE_NAME = 'ledger_lines' THEN
    SELECT created_in INTO parent FROM ledger_entries WHERE copy_id = NEW.copy_id AND id = NEW.entry_id;
  ELSE
    SELECT created_in INTO parent FROM invoices WHERE copy_id = NEW.copy_id AND id = NEW.invoice_id;
  END IF;
  IF parent <> pg_current_xact_id() THEN
    RAISE EXCEPTION '% is closed: lines are only accepted in the transaction that creates it', TG_ARGV[0];
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ledger_line_on_time BEFORE INSERT ON ledger_lines
  FOR EACH ROW EXECUTE FUNCTION check_line_is_on_time('ledger entry');
CREATE TRIGGER invoice_line_on_time BEFORE INSERT ON invoice_lines
  FOR EACH ROW EXECUTE FUNCTION check_line_is_on_time('invoice');

-- A sent invoice never changes. Locking its row still works.
CREATE FUNCTION refuse_invoice_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'invoices are never changed: credit or replace them instead';
END $$;
CREATE TRIGGER invoices_locked BEFORE UPDATE OR DELETE OR TRUNCATE ON invoices
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_invoice_change();
CREATE TRIGGER invoice_lines_locked BEFORE UPDATE OR DELETE OR TRUNCATE ON invoice_lines
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_invoice_change();

-- Legal moves.
CREATE FUNCTION check_item_move() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.state <> NEW.state AND (OLD.state, NEW.state) NOT IN
     (('open', 'queue'), ('open', 'posted'), ('queue', 'posted'),
      ('posted', 'reopened'), ('reopened', 'posted')) THEN
    RAISE EXCEPTION 'item % cannot move from % to %', OLD.id, OLD.state, NEW.state;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER item_moves BEFORE UPDATE ON items
  FOR EACH ROW EXECUTE FUNCTION check_item_move();

-- The app's own database user (tieout_app) can add and read ledger rows, nothing more.
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA public TO tieout_app;
GRANT UPDATE ON items, credited_trips, invoices TO tieout_app;   -- invoices: needed to lock the row

-- The answer key. Only eval's database user (tieout_eval) can read it; tieout_app gets no access.
CREATE SCHEMA answer_key;
CREATE TABLE answer_key.matches (
  copy_id        bigint NOT NULL REFERENCES copies,
  bank_ref       text   NOT NULL,
  invoice_id     text   NOT NULL,
  amount_cents   bigint NOT NULL CHECK (amount_cents > 0),
  PRIMARY KEY (copy_id, bank_ref, invoice_id)
);
CREATE TABLE answer_key.planted_errors (
  copy_id     bigint NOT NULL REFERENCES copies,
  error_kind  text   NOT NULL,
  subject_id  text   NOT NULL,              -- the bank reference, trip or invoice it was planted on
  PRIMARY KEY (copy_id, error_kind, subject_id)
);
GRANT USAGE ON SCHEMA answer_key TO tieout_eval;
GRANT SELECT ON ALL TABLES IN SCHEMA answer_key TO tieout_eval;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tieout_eval;
```

The second migration (§9.6, approved 2026-12-30). To switch a link off, the owner login clears its `link_code`. A copy with no purpose was made on Adam's Mac. The site shows one only when its database is on the same computer, so the live site never does.

```sql
-- 1. Copies: a link code, a purpose, and when the copy was handed out (§9.2, §9.6).
ALTER TABLE copies
  ADD COLUMN link_code      text UNIQUE CHECK (link_code ~ '^[A-Za-z0-9_-]{43}$'),  -- 256 random bits
  ADD COLUMN purpose        text CHECK (purpose IN ('tester', 'visitor', 'read_only')),
  ADD COLUMN handed_out_at  timestamptz,
  ADD CHECK ((link_code IS NULL AND handed_out_at IS NULL)
             OR COALESCE(purpose IN ('tester', 'visitor'), false));

-- A copy is handed out once, so two visitors never get the same one.
CREATE FUNCTION refuse_second_handout() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.handed_out_at IS NOT NULL AND NEW.handed_out_at IS DISTINCT FROM OLD.handed_out_at THEN
    RAISE EXCEPTION 'copy % was already handed out', OLD.id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER handed_out_once BEFORE UPDATE ON copies
  FOR EACH ROW EXECUTE FUNCTION refuse_second_handout();

-- The app can hand out a copy. It can't create one or change anything else on it.
REVOKE INSERT ON copies FROM tieout_app;
GRANT UPDATE (handed_out_at) ON copies TO tieout_app;

-- 2. When each item was first opened, for time per item (§9.4).
CREATE TABLE item_opens (
  copy_id          bigint NOT NULL,
  item_id          bigint NOT NULL,
  first_opened_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (copy_id, item_id),           -- only the first open counts
  FOREIGN KEY (copy_id, item_id) REFERENCES items
);
GRANT SELECT, INSERT (copy_id, item_id) ON item_opens TO tieout_app;  -- the database sets the time

-- 3. A payment has one live cash entry. Once that's reversed, a new one can be posted.
DROP INDEX one_cash_entry_per_payment;
CREATE INDEX cash_entries ON ledger_entries (copy_id, item_id) WHERE kind = 'cash';

CREATE FUNCTION check_one_live_cash_entry() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- Lock the payment, so two cash entries at the same moment can't both pass.
  PERFORM 1 FROM items WHERE copy_id = NEW.copy_id AND id = NEW.item_id FOR UPDATE;
  IF EXISTS (
    SELECT 1 FROM ledger_entries e
    WHERE e.copy_id = NEW.copy_id AND e.item_id = NEW.item_id AND e.kind = 'cash'
      AND NOT EXISTS (SELECT 1 FROM ledger_entries r
                      WHERE r.copy_id = e.copy_id AND r.reverses_entry_id = e.id)
  ) THEN
    RAISE EXCEPTION 'payment % already has a cash entry', NEW.item_id
      USING ERRCODE = 'unique_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER one_live_cash_entry BEFORE INSERT ON ledger_entries
  FOR EACH ROW WHEN (NEW.kind = 'cash') EXECUTE FUNCTION check_one_live_cash_entry();
```

**2. What enforces each rule**

| Rule | Enforced by |
|---|---|
| I1 | A trigger at commit adds up each entry's lines. The app checks first, to give a clearer error |
| I3 | `UNIQUE (copy_id, bank_ref)` on payments |
| I5 | The primary key on decisions, plus one match entry, one credit entry and one unapply entry per decision |
| No trip credited twice | A unique index on credited trips. Reversing the credit releases the trip |
| I6 | Triggers refuse update, delete and truncate, and the app's database user isn't allowed to do any of them |
| A posted entry gains no lines | A trigger accepts lines only in the transaction that creates the entry |
| One live cash entry per payment | A trigger locks the payment and refuses a second one until the first is reversed |
| No copy handed out twice (§9.2) | A trigger refuses to change `handed_out_at` once it's set, and it's the only column of `copies` the app can change |
| Time per item starts at the first open (§9.4) | The primary key on `item_opens`. The database sets the time |
| A sent invoice never changes (§3.2) | Triggers refuse every edit, and accept lines only in the transaction that creates the invoice |

A constraint can't enforce these, so they need code and tests:
- I2 and I8, which compare totals across the whole ledger. `ledger check` covers them.
- A trip never being billed on two live invoices. The database only blocks repeats within one invoice.
- An invoice never being paid more than it owes. That's the lock and balance check.
- "Same reference, different details" being held instead of skipped (§4.1).
- I7. The AI code must never write to decisions or the ledger.

**3. Item states.** Payments and corrections move the same way. A trigger refuses every move that isn't drawn here.

```mermaid
stateDiagram-v2
    [*] --> open
    open --> posted: rule 1 posts
    open --> queue: needs a person
    queue --> posted: accept
    posted --> reopened: disagree
    reopened --> posted: keep, or reverse and repost
```

- Reject removes the suggestion, and the payment stays in the queue.
- If a wrong match is reversed before the right invoice is known, the payment stays reopened.

## §7 Posting and crashes · Status: APPROVED (2026-12-29)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. From "approved" to "aging updated".** Steps 1–5 are one transaction: all of them are saved, or none are.
1. Check that the item is still undecided.
2. Save the decision: who, what and when.
3. Move the matched amount from Unapplied Cash to Accounts Receivable.
4. Post the credit memo, if there is one.
5. Mark the payment done, and commit.
6. Tell the browser.
7. Aging needs no step of its own: it's calculated from the ledger the next time someone opens it (§5.5).

**2. If the process dies**

| When | In the database | After the restart |
|---|---|---|
| Between any of steps 1–5 | Nothing from this accept | The item is still open. The person presses Accept again |
| After the commit, before the browser hears | Everything | Pressing Accept again shows the existing result and posts nothing |
| Between two automatic matches (number 40 of 70) | The first 40, each in its own transaction | Run it again, and only the other 30 post |
| Partway through a bank file (30 of 51) | The first 30, each in its own transaction, plus the expected count, which was saved first | Every page shows "30 of 51 loaded". Nothing from that file posts until the file is loaded again, which skips the 30 and adds the 21 |

No half-posted state can exist, so there's no delete or override button.

**3. Outbox or one transaction.** One transaction. An accept sends no email and calls no other system, so nothing is left to do after the save. If Tieout ever talks to another system, revisit this. → ADR-0003

**4. Two people at once.** The first decision to reach the database wins, and a database rule allows only one decision per item and round (§6). The second person sees who decided, what and when, and can press Disagree. That sends the item back to the queue for another look. If the first decision was wrong, it's reversed and reposted (§5.3).

## §8 Review queue, aging and scorecard · Status: APPROVED (2026-12-30)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Evidence before approving.** The item page shows:
- **The payment and its note:** payer name, date, amount, and the note exactly as the bank sent it.
- **The invoice and the gap:** open balance, amount paid, and the difference.
- **The trip log for the route:** each disputed day, whether it ran, and who corrected it and when.
- **The suggestion**, when there is one. It says what it would do, what stays open and why: "Credit $1,200, leaves $1,600 open, because..." There's no separate panel for rules or balances.

**2. Rubber-stamping.** Accept works only on the item page, never from the queue list. For an AI suggestion, no invoice is preselected: the person ticks each one before Accept works. A careless person can still tick without reading, and tester T2 measures that.

**3. Aging**
- Age counts from the invoice date to today's date. Fairmont's October 31 invoice is 58 days old on December 28.
- A reissued invoice counts from its own date. Alder's replacement, dated November 20, is 38 days old that day, not 58.
- An account is flagged "nearing 60 days" when its oldest open invoice reaches 45 days.
- The columns are 0–30, 31–60, 61–90 and over 90 days, and the flag changes to "over 60 days" on day 61.

**4. Scorecard measures.** Labeled "simulated month".

| Measure | Formula |
|---|---|
| Exceptions | Payments that need a person ÷ all payments. Held trips aren't counted |
| Rework | Postings reversed ÷ all postings |
| Wrong automatic postings | Count of automatic postings that don't match the answer key (added 2026-12-30) |
| Invoices that need a correction | Invoices that billed a trip the log now says didn't run or was a copy ÷ all invoices sent. Counted the same way in every run, whether or not anyone has acted (added 2026-12-30) |
| Billing corrections made | Invoices credited or reissued so far ÷ all invoices sent |
| Data completeness | Trips that arrived with no problem ÷ all trips, before any fixes: 8,824 ÷ 8,912 = 99.0% for seed 7. The same in every run |
| Bad trips billed | Count of trips that arrived with a problem and still went onto a regular invoice unfixed |
| Cycle time | Days from invoice date to payment date. The same in every run, because the customer decides when to pay |

- Cycle time is the average over matched payments.
- Adoption is left out: there are no real users to measure.

**5. Baselines.** Two, on the same month, shown side by side:

| Run | Trip checks | Matching |
|---|---|---|
| Nothing | None | None, so a person handles every payment |
| Basic matching | None | Only an exact invoice number with the exact amount |
| Tieout | All of §3 | All of §4 |

**What the baselines assume** (added 2026-12-30)
- **Bad trips:** with no trip checks, a trip is billed when its route is known and the log says it ran. Trips with a blank status aren't billed.
- **What customers pay:** the invoice they were sent, minus any duplicate day. So a duplicate breaks the exact match, but a trip with a missing bus number doesn't.
- **Wrong postings:** basic matching's wrong postings get their own row. They aren't rework, because nobody reversed them.
- **Nobody works through a baseline,** so its rework and corrections made stay at 0.

A finance director would say nobody works with no matching at all. The second baseline answers that. The README's first line gives both results, and the scorecard states what each baseline skips.

**6. Edit, and who decided** (added 2026-12-30)
- **Edit opens on the item page,** under the evidence, so nobody changes an amount without seeing it.
- **Which invoices:** the payer's own open invoices, plus any open invoice the note names, marked with its customer's name. If the payer is unknown, every customer's. Dunmerrow's $6,270 payment names another customer's invoice, and that one can be chosen, but nobody else's.
- **Credits:** the person ticks each missed trip to credit, and can only tick trips the log says didn't run. Trips left out go back in the queue as a correction.
- **Names:** before a first decision, the person picks clerk-1 to clerk-5 from a list, and the browser remembers it. Nobody types a name, so no real name is saved. Two people can pick the same one.

## §9 Hosting and testers · Status: APPROVED (2026-12-30)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. Where it runs.** The web app on Render's free plan, the database on Neon's free plan. Cost: $0. → ADR-0004
- Render's own free database would expire after 30 days, before a recruiter opens the link in February.
- The app sleeps after 15 idle minutes and the database after 5, so the first visit takes about a minute. The README says so.
- The live site gets only the app's database login. It has no owner login, no answer key login and no AI key.

**2. Copies without logins**
- **Testers:** each gets a copy of the same month behind a long random link. A wrong link shows nothing, and a link can be switched off.
- **Visitors:** the public address shows a finished month, read-only. A "Try it" button hands out one of 20 copies made in advance. When none are left, visitors still have the read-only month.
- One copy per visit was rejected: at an estimated 3 MB each, about 300 visits would fill Neon's 1 GB, and ledger rows can't be deleted.

**3. Background work.** One GitHub Actions job, started by hand, creates copies, bills them, matches them and loads the saved AI answers. It also tops up the 20 visitor copies. The live database's owner login is a GitHub secret. The AI key stays on Adam's Mac, so the job never calls the AI.

**4. Time per item.** From first opening the item to the decision, breaks included. T3 opens at 10:00, leaves for 20 minutes and accepts at 10:23: that's 23 minutes. Results use the median, so one long break among 20 items barely moves it.

**5. A run that breaks.** The tester starts over with a new copy and a new link. The broken run is kept and reported, but not counted.

**6. Details**
- The 20 exceptions are the first 20 in the queue. Every copy uses seed 7, so they're the same for everyone.
- §6 needs a second migration. `copies` gets a link code, a purpose (tester, visitor or read-only) and the time it was handed out. A new table records when each item was first opened.

**7. Links, the finished month and times** (added 2026-12-30)
- **"Try it" pressed again:** the browser remembers its copy and goes back to it. So one visitor can't use up all 20 by pressing again. A private window still gets a new copy.
- **The finished month:** a script accepts every item with exactly one suggestion: 19 payments and the 3 late corrections in seed 7. The other 6 payments stay in the queue. The page says a script accepted them, and the log names `script`, not a clerk.
- **Read-only** is enforced twice: the site refuses every decision, and the database connection for that month can't write.
- **An item decided more than once:** both times are reported. T5 opens at 10:00, accepts wrongly at 10:05 and corrects it at 10:12: 5 minutes to the first decision, 12 to the last. Each gets its own median.

**8. The deploy** (added 2026-12-30)
- **The live site follows `main`.** Session 3 is merged first, then Session 4. Only merged work that passed CI goes live.
- **The job prints the tester links.** The repo is public, so anyone reading the job's output can open them. Adam chose this knowing it. A spoiled run follows item 5.
- **Measured size:** 3.5 MB a copy on average, against the 3 MB estimate (11 copies on a local Postgres 17). Neon's 1 GB holds about 280.
- **Time to make copies:** each one makes about 6,400 small database calls. The job makes 8 at a time.

**9. The testers' results** (added 2026-12-31)
- **Two error rates:** wrong at first, and still wrong at the end, like the two times in item 7. An item counts as wrong at first even if it's fixed later. T2 accepts a wrong suggestion and never notices; T5 rejects a good match, then fixes it. Both are wrong at first, but only T2's books end up wrong.
- **What counts as right:** the same invoices and cash amounts as the answer key. Credits aren't scored. Items nobody decided are listed, not counted.
- **T1 takes its answers from the answer key,** so it tests that the normal path works. Its 0 errors are true by design, and the report says so. The scripts live in `tests/`, the only place besides `eval` and the scorecard that may read the key.
- **T2 gets one wrong AI suggestion,** planted in T2's copy before anyone opens it. It pays the wrong invoice in full, and still adds up. The report names it.
- **T2 leaves the 4 items with no suggestion,** because there's nothing to accept.

## §10 Failure modes · Status: APPROVED (2026-12-30)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

| Failure | How you detect it | What the user sees | Recovery |
|---|---|---|---|
| The process dies during an accept (§7.2) | Nothing was saved, so the item is still undecided | The item, still open | Press Accept again. It posts once |
| The database stops answering during an accept | The request times out | "Checking whether this posted." The page keeps asking, and never presses Accept itself | It shows the posting, or gives the Accept button back if nothing posted |
| A bank file loads only partway (§7.2) | Fewer payments than the expected count saved first | "30 of 51 loaded" on every page | Load the file again. It skips the 30 and adds the 21 |
| The bank sends a known reference with different details (§4.1) | The reference exists, but the amount, date or payer differs | The line is held for a person and isn't counted as cash | A person checks it with the bank |
| Received doesn't equal applied plus unapplied | Checked before every posting and on every page, and by `ledger check` | "OFF BY 250.00" in red. Accept is off everywhere in that copy, and automatic matches stop. Everything can still be read | Find the bug and write a failing test. Fix the ledger with new correcting entries, never edits. Posting resumes when it ties |
| The wrong customer's invoice was paid (§5.3) | A person presses Disagree, or `eval` finds it in the simulated months | The item is reopened, with who decided, what and when | Reverse and repost |
| Two people decide the same item (§7.4) | The database refuses the second decision | Who decided, what and when, and a Disagree button | None needed. It posted once |
| The AI stops partway (8 of 14 answers) | Payments with no saved answer | Nothing on the live site, which never calls the AI | Keep the 8 and ask again for the 6 before making copies. If the AI is still down, those 6 go to a person |
| The AI gives a bad answer (§4.5) | An invented invoice, another customer's invoice, or amounts that don't add up | A completed suggestion, or none | Automatic, by the rules in §4.5 |
| No visitor copies are left (§9.2) | None of the 20 is unused | The read-only month, and a note that all copies are in use | Run the GitHub Actions job to add more |

While posting is stopped, correcting entries are posted with the owner login by a command, not from the site.

## §11 Cut list · Status: APPROVED (2026-12-30)
Decisions are Adam's, made in the review chat and copied in by Claude Code.

**1. When.** If the golden case doesn't post correctly and survive the crash test once Session 3's 5 hours are used, cutting starts, however close the fix feels.

**2. What goes, in order.** Stop cutting as soon as the time is back.

| # | Cut | What changes |
|---|---|---|
| 1 | AI suggestions | Leftovers go to a person with no suggestion. The scorecard and README say there's no AI |
| 2 | Cancel and reissue | All 6 late corrections become credits, so §2, §3 and the generator change |
| 3 | The "Try it" button | Visitors get only the read-only month. Testers keep their links |
| 4 | The basic matching baseline | One baseline, and the README gives one number and says what it skips |
| 5 | Resuming a bank file | A file loads completely or not at all. This saves time only if it isn't built yet |
| 6 | Some of the five testers | Fewer run on Saturday, January 2, and the definition of done and README say how many. The date doesn't move |

**3. Never cut.** The crash tests, the `eval` check for 0 wrong automatic postings, and the Excel export.

---

### ADRs expected (use `week-02-redline-live/adr-template.md`)
| # | Decision |
|---|---|
| 0001 | What makes a payment a duplicate (§4) |
| 0002 | When a match may post without a person (§4) |
| 0003 | Outbox or single transaction (§7) |
| 0004 | Hosting and tester isolation (§9) |
| 0005 | Hold the line or the whole invoice (§3), optional |
