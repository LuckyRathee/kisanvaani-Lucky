-- KisanVaani database schema.
-- The loader runs this file (as the postgres superuser) every time it starts,
-- then fills the tables from data-pack/structured/*.csv.
-- Tickets are kept between restarts; everything else is rebuilt from the CSVs.

CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- Who is asking. The data-api sets these three per transaction with
-- set_config(..., true), taken from the verified login token. Nothing a user
-- types can change them.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app_user() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.user_id', true), '') $$;
CREATE OR REPLACE FUNCTION app_role() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.role', true), '') $$;
CREATE OR REPLACE FUNCTION app_district() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.district', true), '') $$;

DROP TABLE IF EXISTS
  farmers, staff, mandi_prices, msp_procurement, depots, depot_inventory, orders,
  cold_storage, storage_bookings, loans, ledger, insurance_claims, schemes,
  subsidy_applications, chemicals, dose_limits, glossary, data_issues
CASCADE;

-- ---------------------------------------------------------------------------
-- People
-- ---------------------------------------------------------------------------
CREATE TABLE farmers (
  farmer_id          text PRIMARY KEY,
  name               text NOT NULL,
  phone              text NOT NULL,
  state              text NOT NULL,
  district           text NOT NULL,
  village            text NOT NULL,
  preferred_language text NOT NULL,
  land_acres         numeric NOT NULL,
  category           text NOT NULL,
  crops              text[] NOT NULL,
  field_officer_id   text NOT NULL,
  member_since       date
);

CREATE TABLE staff (
  staff_id  text PRIMARY KEY,
  name      text NOT NULL,
  role      text NOT NULL,          -- field_officer | expert | admin
  state     text,
  district  text,
  villages  text[],
  domains   text[],
  languages text[]
);

-- ---------------------------------------------------------------------------
-- Public reference and market data
-- ---------------------------------------------------------------------------
CREATE TABLE mandi_prices (
  date            date NOT NULL,
  state           text NOT NULL,
  district        text NOT NULL,
  mandi           text NOT NULL,
  commodity       text NOT NULL,
  variety         text,
  unit            text NOT NULL,
  min_price       numeric NOT NULL,
  max_price       numeric NOT NULL,
  modal_price     numeric NOT NULL,
  arrivals_tonnes numeric,
  source          text,
  quality_flag    text,             -- set by the loader when a row looks wrong
  PRIMARY KEY (date, mandi, commodity)
);

CREATE TABLE msp_procurement (
  commodity                           text NOT NULL,
  season                              text NOT NULL,
  msp_rs_per_quintal                  numeric,
  coop_procurement_rate_rs_per_quintal numeric,
  coop_procures                       boolean,
  note                                text,
  PRIMARY KEY (commodity, season)
);

CREATE TABLE depots (
  depot_id        text PRIMARY KEY,
  name            text NOT NULL,
  state           text NOT NULL,
  district        text NOT NULL,
  villages_served text[] NOT NULL,
  phone           text,
  open_hours      text
);

CREATE TABLE depot_inventory (
  depot_id          text NOT NULL REFERENCES depots,
  item_id           text NOT NULL,
  item_name         text NOT NULL,
  unit              text NOT NULL,
  qty_available     numeric NOT NULL,
  price_rs_per_unit numeric NOT NULL,
  next_restock_date date,
  last_updated      timestamptz,
  PRIMARY KEY (depot_id, item_id)
);

CREATE TABLE cold_storage (
  facility_id                   text PRIMARY KEY,
  name                          text NOT NULL,
  state                         text NOT NULL,
  district                      text NOT NULL,
  location                      text NOT NULL,
  capacity_quintal              numeric NOT NULL,
  free_quintal                  numeric NOT NULL,
  rate_rs_per_quintal_per_month numeric NOT NULL,
  suitable_for                  text[] NOT NULL,
  min_booking_quintal           numeric,
  last_updated                  timestamptz
);

CREATE TABLE schemes (
  scheme_id            text PRIMARY KEY,
  name                 text NOT NULL,
  domain               text,
  current_document     text,
  superseded_documents text[],
  states               text
);

CREATE TABLE chemicals (
  chemical     text PRIMARY KEY,
  type         text,
  status       text NOT NULL,        -- approved | restricted | banned
  aliases      text[] NOT NULL,
  notes        text,
  dataset_note text
);

CREATE TABLE dose_limits (
  chemical                          text NOT NULL REFERENCES chemicals,
  crop                              text NOT NULL,
  target                            text NOT NULL,
  max_dose_per_acre                 numeric NOT NULL,
  dose_unit                         text NOT NULL,
  water_litres_per_acre             numeric,
  pre_harvest_interval_days         integer,
  max_sprays_per_season             integer,
  do_not_spray_if_rain_within_hours integer,
  dataset_note                      text,
  PRIMARY KEY (chemical, crop, target)
);

CREATE TABLE glossary (
  term      text NOT NULL,
  language  text NOT NULL,
  romanised text,
  english   text NOT NULL,
  category  text,
  PRIMARY KEY (term, language)
);

-- ---------------------------------------------------------------------------
-- Private, per-farmer records
-- ---------------------------------------------------------------------------
CREATE TABLE orders (
  order_id          text PRIMARY KEY,
  farmer_id         text NOT NULL REFERENCES farmers,
  depot_id          text REFERENCES depots,
  item_id           text,
  item_name         text,
  qty               numeric,
  unit              text,
  amount_rs         numeric,
  payment_mode      text,
  status            text NOT NULL,
  ordered_on        date,
  expected_delivery date,
  delivered_on      date,
  delay_reason      text,
  quality_flag      text
);

CREATE TABLE storage_bookings (
  booking_id       text PRIMARY KEY,
  farmer_id        text NOT NULL REFERENCES farmers,
  facility_id      text REFERENCES cold_storage,
  commodity        text,
  quantity_quintal numeric,
  from_date        date,
  to_date          date,
  status           text,
  amount_due_rs    numeric
);

CREATE TABLE loans (
  loan_id                   text PRIMARY KEY,
  farmer_id                 text NOT NULL REFERENCES farmers,
  type                      text,
  sanctioned_limit_rs       numeric,
  outstanding_rs            numeric,
  interest_rate_pct         numeric,
  prompt_repayment_rate_pct numeric,
  next_due_date             date,
  next_due_amount_rs        numeric,
  status                    text,
  days_overdue              integer,
  lender                    text
);

CREATE TABLE ledger (
  txn_id                    text PRIMARY KEY,
  farmer_id                 text NOT NULL REFERENCES farmers,
  date                      date,
  type                      text,
  amount_rs                 numeric,
  description               text,
  reference                 text,
  member_account_balance_rs numeric,
  pending                   boolean NOT NULL DEFAULT false
);

CREATE TABLE insurance_claims (
  claim_id           text PRIMARY KEY,
  farmer_id          text NOT NULL REFERENCES farmers,
  scheme             text,
  crop               text,
  season             text,
  sum_insured_rs     numeric,
  loss_reported_on   date,
  cause              text,
  status             text,
  assessed_loss_pct  numeric,
  approved_amount_rs numeric,
  paid_on            date,
  rejection_reason   text
);

CREATE TABLE subsidy_applications (
  application_id text PRIMARY KEY,
  farmer_id      text NOT NULL REFERENCES farmers,
  scheme_id      text REFERENCES schemes,
  applied_on     date,
  area_acres     numeric,
  status         text,
  subsidy_rs     numeric,
  paid_on        date,
  note           text
);

-- ---------------------------------------------------------------------------
-- Things the system creates
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tickets (
  ticket_id       text PRIMARY KEY,
  farmer_id       text NOT NULL,
  question        text NOT NULL,
  language        text,
  domain          text NOT NULL,   -- crop_health | inputs | finance | schemes | supply_chain | market
  reason          text NOT NULL,   -- banned_chemical | no_source | low_confidence | ...
  status          text NOT NULL DEFAULT 'open',
  assigned_expert text,
  answer          text,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE SEQUENCE IF NOT EXISTS ticket_seq;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS answered_at timestamptz;   -- added after the first tickets existed
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS details text;              -- for the expert, e.g. what a photo showed

-- The photo a farmer sent with a question that went to an expert. A small
-- JPEG copy (no EXIF, so no location), on its own table so listing tickets
-- doesn't carry images around.
CREATE TABLE IF NOT EXISTS ticket_photos (
  ticket_id  text PRIMARY KEY REFERENCES tickets(ticket_id),
  jpeg       bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE data_issues (
  id         serial PRIMARY KEY,
  table_name text NOT NULL,
  row_key    text,
  problem    text NOT NULL,
  handling   text NOT NULL,
  severity   text NOT NULL        -- info | warn | error
);

-- ---------------------------------------------------------------------------
-- Knowledge documents, cut into chunks with an embedding each. Filled by the
-- knowledge-ingest container, not the loader, and kept between restarts like
-- tickets: re-embedding everything every start would be slow. A chunk is
-- redone only when its document, the model or the reading code changes
-- (content_hash). All of it is public, so no row-level security here.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS doc_chunks (
  doc_id          text NOT NULL,
  chunk_no        int  NOT NULL,
  path            text NOT NULL,
  title           text NOT NULL,
  version         int,
  effective_from  date,
  superseded_by   text,              -- set on the 2025 drip circular
  language        text NOT NULL,
  domains         text[] NOT NULL,
  states          text[] NOT NULL,   -- {ALL} or e.g. {Maharashtra,Telangana}
  crop            text,
  page            int  NOT NULL,
  heading         text,
  text            text NOT NULL,
  method          text NOT NULL,     -- text | ocr
  content_hash    text NOT NULL,
  embedding       vector(1024) NOT NULL,
  PRIMARY KEY (doc_id, chunk_no)
);

-- ---------------------------------------------------------------------------
-- The app role. Services connect as kv_app, which is not a superuser and does
-- not own the tables, so row-level security always applies to it.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kv_app') THEN
    CREATE ROLE kv_app LOGIN;
  END IF;
END $$;

GRANT USAGE ON SCHEMA public TO kv_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO kv_app;
-- Tickets: the app can add them, and change only the answer and status.
REVOKE UPDATE ON tickets FROM kv_app;
GRANT INSERT ON tickets, ticket_photos TO kv_app;
GRANT UPDATE (status, answer, answered_at) ON tickets TO kv_app;
GRANT USAGE ON SEQUENCE ticket_seq TO kv_app;
REVOKE SELECT ON data_issues FROM kv_app;      -- read through admin_data_issues() below

-- ---------------------------------------------------------------------------
-- Row-level security on everything private
-- ---------------------------------------------------------------------------
ALTER TABLE farmers ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff ENABLE ROW LEVEL SECURITY;
ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
ALTER TABLE ticket_photos ENABLE ROW LEVEL SECURITY;

-- Which farmers the current user may see at all. SECURITY DEFINER so it can
-- read farmers/tickets without tripping over their own policies.
CREATE OR REPLACE FUNCTION visible_farmer(fid text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT CASE app_role()
    WHEN 'farmer' THEN fid = app_user()
    WHEN 'field_officer' THEN EXISTS (
      SELECT 1 FROM farmers f WHERE f.farmer_id = fid AND f.district = app_district())
    WHEN 'expert' THEN EXISTS (
      SELECT 1 FROM tickets t
      WHERE t.farmer_id = fid AND t.assigned_expert = app_user() AND t.status = 'open')
    ELSE false          -- admin and anyone unknown: no farmer records
  END
$$;

DROP POLICY IF EXISTS farmers_visible ON farmers;
CREATE POLICY farmers_visible ON farmers FOR SELECT USING (visible_farmer(farmer_id));

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['orders','storage_bookings','loans','ledger',
                           'insurance_claims','subsidy_applications']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS %I ON %I', t || '_visible', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR SELECT USING (visible_farmer(farmer_id))',
                   t || '_visible', t);
  END LOOP;
END $$;

-- Staff rows: everyone can see their own; other staff details aren't needed.
DROP POLICY IF EXISTS staff_self ON staff;
CREATE POLICY staff_self ON staff FOR SELECT USING (staff_id = app_user());

-- Tickets: farmers see their own, officers their district, experts the ones
-- assigned to them. Anyone logged in can raise a ticket for themselves.
DROP POLICY IF EXISTS tickets_read ON tickets;
CREATE POLICY tickets_read ON tickets FOR SELECT USING (
  CASE app_role()
    WHEN 'farmer' THEN farmer_id = app_user()
    WHEN 'field_officer' THEN visible_farmer(farmer_id)
    WHEN 'expert' THEN assigned_expert = app_user()
    ELSE false
  END);
DROP POLICY IF EXISTS tickets_insert ON tickets;
CREATE POLICY tickets_insert ON tickets FOR INSERT WITH CHECK (
  app_role() = 'farmer' AND farmer_id = app_user());
DROP POLICY IF EXISTS tickets_answer ON tickets;
CREATE POLICY tickets_answer ON tickets FOR UPDATE USING (
  app_role() = 'expert' AND assigned_expert = app_user());

-- A ticket's photo: seen by whoever can see the ticket (the tickets policy
-- applies inside this check), added only by the farmer who raised it.
DROP POLICY IF EXISTS ticket_photos_read ON ticket_photos;
CREATE POLICY ticket_photos_read ON ticket_photos FOR SELECT USING (
  EXISTS (SELECT 1 FROM tickets t WHERE t.ticket_id = ticket_photos.ticket_id));
DROP POLICY IF EXISTS ticket_photos_insert ON ticket_photos;
CREATE POLICY ticket_photos_insert ON ticket_photos FOR INSERT WITH CHECK (
  app_role() = 'farmer' AND EXISTS (
    SELECT 1 FROM tickets t WHERE t.ticket_id = ticket_photos.ticket_id AND t.farmer_id = app_user()));

-- Login lookup. The gateway needs to know a user's role before it can set
-- app.role, so this one function is allowed to look past row-level security.
-- It returns only what's needed to log in: no names or phone numbers.
CREATE OR REPLACE FUNCTION lookup_user(uid text)
RETURNS TABLE (user_id text, role text, district text, domains text[], languages text[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT farmer_id, 'farmer', district, NULL::text[], ARRAY[preferred_language]
  FROM farmers WHERE farmer_id = uid
  UNION ALL
  SELECT staff_id, role, district, domains, languages
  FROM staff WHERE staff_id = uid
$$;

-- Pick an expert for a ticket: same domain, and the farmer's language if possible.
CREATE OR REPLACE FUNCTION pick_expert(dom text, lang text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT staff_id FROM staff
  WHERE role = 'expert' AND dom = ANY(domains)
  ORDER BY (lang = ANY(languages)) DESC, staff_id
  LIMIT 1
$$;

CREATE OR REPLACE FUNCTION admin_data_issues()
RETURNS SETOF data_issues LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT * FROM data_issues WHERE app_role() = 'admin' ORDER BY id
$$;

GRANT EXECUTE ON FUNCTION lookup_user(text), pick_expert(text, text),
  visible_farmer(text), admin_data_issues() TO kv_app;
