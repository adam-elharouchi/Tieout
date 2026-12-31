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
