-- Additive only: existing rows and columns are preserved.
CREATE TABLE resellers (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE CHECK (email = lower(email)),
  website TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','active','suspended','rejected')),
  markup_percent NUMERIC(9,4) CHECK (markup_percent >= 0),
  rate_per_minute INT NOT NULL DEFAULT 60 CHECK (rate_per_minute > 0),
  daily_order_limit INT CHECK (daily_order_limit >= 0),
  daily_spend_limit NUMERIC(18,6) CHECK (daily_spend_limit >= 0),
  allowed_ips TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE reseller_keys (
  id BIGSERIAL PRIMARY KEY,
  reseller_id BIGINT NOT NULL REFERENCES resellers(id),
  prefix TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_used_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ
);
CREATE TABLE reseller_wallets (
  reseller_id BIGINT PRIMARY KEY REFERENCES resellers(id),
  balance NUMERIC(18,6) NOT NULL DEFAULT 0 CHECK (balance >= 0)
);
CREATE TABLE reseller_transactions (
  id BIGSERIAL PRIMARY KEY,
  reseller_id BIGINT NOT NULL REFERENCES resellers(id),
  type TEXT NOT NULL CHECK (type IN ('deposit','order_payment','refund','admin_adjustment')),
  amount NUMERIC(18,6) NOT NULL CHECK (amount <> 0),
  balance_after NUMERIC(18,6) NOT NULL,
  description TEXT NOT NULL,
  reference TEXT NOT NULL UNIQUE,
  admin_id BIGINT REFERENCES admins(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX reseller_tx_owner ON reseller_transactions(reseller_id, id DESC);
CREATE TRIGGER reseller_ledger_immutable BEFORE UPDATE OR DELETE ON reseller_transactions FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TABLE reseller_prices (
  reseller_id BIGINT NOT NULL REFERENCES resellers(id),
  service_id BIGINT NOT NULL REFERENCES services(id),
  price_per_1000 NUMERIC(18,6) NOT NULL CHECK (price_per_1000 > 0),
  PRIMARY KEY (reseller_id, service_id)
);
CREATE TABLE reseller_usage (
  reseller_id BIGINT NOT NULL REFERENCES resellers(id),
  day DATE NOT NULL,
  action TEXT NOT NULL,
  calls INT NOT NULL DEFAULT 0,
  errors INT NOT NULL DEFAULT 0,
  PRIMARY KEY (reseller_id, day, action)
);

ALTER TABLE orders ALTER COLUMN user_id DROP NOT NULL;
ALTER TABLE orders ADD COLUMN reseller_id BIGINT REFERENCES resellers(id);
ALTER TABLE orders ADD COLUMN runs INT;
ALTER TABLE orders ADD COLUMN interval_minutes INT;
ALTER TABLE orders ADD CONSTRAINT orders_one_owner CHECK ((user_id IS NULL) <> (reseller_id IS NULL));
CREATE UNIQUE INDEX orders_reseller_key ON orders(reseller_id, idempotency_key) WHERE reseller_id IS NOT NULL;
CREATE INDEX orders_reseller ON orders(reseller_id, id DESC);
ALTER TABLE deposits ALTER COLUMN user_id DROP NOT NULL;
ALTER TABLE deposits ADD COLUMN reseller_id BIGINT REFERENCES resellers(id);
ALTER TABLE deposits ADD CONSTRAINT deposits_one_owner CHECK ((user_id IS NULL) <> (reseller_id IS NULL));
CREATE UNIQUE INDEX deposits_hash_reseller ON deposits(reseller_id, tx_hash) WHERE status IN ('Verifying','Confirmed');

ALTER TABLE services ADD COLUMN drip_feed BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE support_attachments (
  id BIGSERIAL PRIMARY KEY,
  ticket_id BIGINT NOT NULL REFERENCES support_tickets(id),
  admin_id BIGINT REFERENCES admins(id),
  filename TEXT NOT NULL,
  mime TEXT NOT NULL,
  size INT NOT NULL CHECK (size > 0 AND size <= 2097152),
  data BYTEA NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX attachments_ticket ON support_attachments(ticket_id);

CREATE TABLE device_tokens (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  token TEXT NOT NULL UNIQUE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE users ADD COLUMN marketing_email BOOLEAN NOT NULL DEFAULT FALSE;
-- Old notifications are never pushed retroactively.
ALTER TABLE notifications ADD COLUMN push_state TEXT NOT NULL DEFAULT 'skip';
ALTER TABLE notifications ALTER COLUMN push_state SET DEFAULT 'pending';
CREATE TABLE push_deliveries (
  notification_id BIGINT NOT NULL REFERENCES notifications(id),
  device_id BIGINT NOT NULL REFERENCES device_tokens(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent','failed')),
  attempts INT NOT NULL DEFAULT 0,
  PRIMARY KEY (notification_id, device_id)
);
CREATE TABLE campaigns (
  id BIGSERIAL PRIMARY KEY,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  segment TEXT NOT NULL,
  channels TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','scheduled','sending','sent','canceled')),
  scheduled_at TIMESTAMPTZ,
  created_by BIGINT REFERENCES admins(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE campaign_deliveries (
  campaign_id BIGINT NOT NULL REFERENCES campaigns(id),
  user_id BIGINT NOT NULL REFERENCES users(id),
  channel TEXT NOT NULL CHECK (channel IN ('inapp','push','email')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent','failed','skipped')),
  attempts INT NOT NULL DEFAULT 0,
  error TEXT,
  PRIMARY KEY (campaign_id, user_id, channel)
);
CREATE INDEX campaign_pending ON campaign_deliveries(status) WHERE status='pending';

INSERT INTO permissions VALUES ('resellers.manage'),('campaigns.manage');
INSERT INTO role_permissions VALUES ('super_admin','resellers.manage'),('super_admin','campaigns.manage');
