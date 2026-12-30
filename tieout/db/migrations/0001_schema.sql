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
