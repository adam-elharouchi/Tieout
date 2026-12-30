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
2. An item goes in the queue showing the corrected trips, the old amount and the new amount. Nothing posts until a person approves it.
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

**3. Matching rules.** In order, in `docs/matching.md`. The first rule that fits wins, and the match records which rule fired.

**4. Posting without a person.** Only when all of these are true: the payment names an open invoice, the amount equals that invoice's open balance, the payer name is a known name for that invoice's customer, the customer has no other open invoice for the same amount, and the payment isn't flagged as a twin. A near-miss name, even a typo, goes to a person. Target: at least 70% of payments post automatically, with 0 wrong. → ADR-0002

**5. AI**
- **When:** only after every fixed rule fails to post or suggest anything.
- **Receives:** the payment, its note, and that customer's open invoices. If the customer is unknown, the AI isn't called and a person handles it. The same goes for a payment that names one customer's invoice but carries another customer's name.
- **Returns:** invoice numbers, the amount for each, and a short reason quoting the words in the note it relied on.
- **When a check fails:** drop the invalid invoices, then search that customer's other open invoices for the remaining amount.
  - One set brings the total to the exact payment: show the completed suggestion.
  - Two or more sets do: show each one, with nothing preselected.
  - None does: discard the whole answer. The person sees no suggestion.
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

**2. What enforces each rule**

| Rule | Enforced by |
|---|---|
| I1 | A trigger at commit adds up each entry's lines. The app checks first, to give a clearer error |
| I3 | `UNIQUE (copy_id, bank_ref)` on payments |
| I5 | The primary key on decisions, plus one match entry, one credit entry and one unapply entry per decision |
| No trip credited twice | A unique index on credited trips. Reversing the credit releases the trip |
| I6 | Triggers refuse update, delete and truncate, and the app's database user isn't allowed to do any of them |
| A posted entry gains no lines | A trigger accepts lines only in the transaction that creates the entry |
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
