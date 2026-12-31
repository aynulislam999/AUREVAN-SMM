CREATE TABLE users (
  id BIGSERIAL PRIMARY KEY,
  email TEXT NOT NULL UNIQUE CHECK (email = lower(email)),
  name TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  email_verified BOOLEAN NOT NULL DEFAULT FALSE,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
  can_order BOOLEAN NOT NULL DEFAULT TRUE,
  can_deposit BOOLEAN NOT NULL DEFAULT TRUE,
  referral_code TEXT NOT NULL UNIQUE,
  device_hash TEXT,
  notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
  last_seen_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE roles (name TEXT PRIMARY KEY);
CREATE TABLE permissions (name TEXT PRIMARY KEY);
CREATE TABLE role_permissions (
  role TEXT NOT NULL REFERENCES roles(name),
  permission TEXT NOT NULL REFERENCES permissions(name),
  PRIMARY KEY (role, permission)
);
CREATE TABLE admins (
  id BIGSERIAL PRIMARY KEY,
  email TEXT NOT NULL UNIQUE CHECK (email = lower(email)),
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL REFERENCES roles(name),
  active BOOLEAN NOT NULL DEFAULT TRUE,
  failed_logins INT NOT NULL DEFAULT 0,
  locked_until TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Server-side sessions so that logout, suspension and password change revoke access at once.
CREATE TABLE sessions (
  id BIGSERIAL PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('user','admin')),
  subject_id BIGINT NOT NULL,
  refresh_hash TEXT NOT NULL UNIQUE,
  previous_hash TEXT,
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ,
  ip TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX sessions_subject ON sessions(kind, subject_id);
CREATE TABLE email_codes (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  purpose TEXT NOT NULL CHECK (purpose IN ('reset','verify')),
  code_hash TEXT NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE rate_limits (
  bucket TEXT PRIMARY KEY,
  window_start TIMESTAMPTZ NOT NULL,
  hits INT NOT NULL
);
CREATE TABLE categories (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  sort INT NOT NULL DEFAULT 0,
  active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE services (
  id BIGSERIAL PRIMARY KEY,
  external_id TEXT UNIQUE,
  category_id BIGINT REFERENCES categories(id),
  display_name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  delivery_info TEXT NOT NULL DEFAULT '',
  service_type TEXT NOT NULL,
  cost_per_1000 NUMERIC(18,6) NOT NULL DEFAULT 0 CHECK (cost_per_1000 >= 0),
  markup_percent NUMERIC(9,4) CHECK (markup_percent >= 0),
  markup_fixed NUMERIC(18,6) CHECK (markup_fixed >= 0),
  price_override NUMERIC(18,6) CHECK (price_override > 0),
  provider_min INT NOT NULL,
  provider_max INT NOT NULL,
  min_override INT,
  max_override INT,
  refill BOOLEAN NOT NULL DEFAULT FALSE,
  cancel BOOLEAN NOT NULL DEFAULT FALSE,
  enabled BOOLEAN NOT NULL DEFAULT FALSE,
  available BOOLEAN NOT NULL DEFAULT TRUE,
  featured BOOLEAN NOT NULL DEFAULT FALSE,
  sort INT NOT NULL DEFAULT 0,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX services_cat ON services(category_id, enabled, available);
CREATE TABLE promo_codes (
  id BIGSERIAL PRIMARY KEY,
  code TEXT NOT NULL UNIQUE CHECK (code = upper(code)),
  kind TEXT NOT NULL CHECK (kind IN ('fixed','percent')),
  value NUMERIC(18,6) NOT NULL CHECK (value > 0),
  max_discount NUMERIC(18,6),
  min_order NUMERIC(18,6) NOT NULL DEFAULT 0,
  usage_limit INT,
  per_user_limit INT NOT NULL DEFAULT 1,
  user_id BIGINT REFERENCES users(id),
  expires_at TIMESTAMPTZ,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (kind <> 'percent' OR value <= 100)
);
CREATE TABLE orders (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  service_id BIGINT NOT NULL REFERENCES services(id),
  service_name TEXT NOT NULL,
  target TEXT NOT NULL,
  quantity INT NOT NULL CHECK (quantity > 0),
  charge NUMERIC(18,6) NOT NULL CHECK (charge >= 0),
  discount NUMERIC(18,6) NOT NULL DEFAULT 0,
  cost NUMERIC(18,6) NOT NULL DEFAULT 0,
  refunded NUMERIC(18,6) NOT NULL DEFAULT 0,
  status TEXT NOT NULL CHECK (status IN ('Pending','Processing','In Progress','Completed','Partial','Canceled','Failed')),
  submit_state TEXT NOT NULL CHECK (submit_state IN ('submitting','accepted','rejected','unknown')),
  external_id TEXT,
  start_count BIGINT,
  remains BIGINT,
  refill_eligible BOOLEAN NOT NULL DEFAULT FALSE,
  cancel_eligible BOOLEAN NOT NULL DEFAULT FALSE,
  cancel_status TEXT CHECK (cancel_status IN ('Requested','Accepted','Rejected','Unknown')),
  sync_problem TEXT,
  synced_at TIMESTAMPTZ,
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, idempotency_key),
  CHECK (refunded >= 0 AND refunded <= charge)
);
CREATE INDEX orders_user ON orders(user_id, id DESC);
CREATE INDEX orders_status ON orders(status);
CREATE UNIQUE INDEX orders_external ON orders(external_id) WHERE external_id IS NOT NULL;
CREATE TABLE order_status_history (
  id BIGSERIAL PRIMARY KEY,
  order_id BIGINT NOT NULL REFERENCES orders(id),
  status TEXT NOT NULL,
  source TEXT NOT NULL,
  note TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE refill_requests (
  id BIGSERIAL PRIMARY KEY,
  order_id BIGINT NOT NULL REFERENCES orders(id),
  external_id TEXT,
  status TEXT NOT NULL DEFAULT 'Requested' CHECK (status IN ('Requested','Processing','Completed','Rejected','Failed','Unknown')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_open_refill ON refill_requests(order_id) WHERE status IN ('Requested','Processing','Unknown');
CREATE TABLE wallets (
  user_id BIGINT PRIMARY KEY REFERENCES users(id),
  balance NUMERIC(18,6) NOT NULL DEFAULT 0 CHECK (balance >= 0)
);
CREATE TABLE wallet_transactions (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  type TEXT NOT NULL CHECK (type IN ('deposit','order_payment','refund','referral_reward','promo_credit','loyalty_redemption','admin_adjustment')),
  amount NUMERIC(18,6) NOT NULL CHECK (amount <> 0),
  balance_after NUMERIC(18,6) NOT NULL,
  description TEXT NOT NULL,
  reference TEXT NOT NULL UNIQUE,
  admin_id BIGINT REFERENCES admins(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX wallet_tx_user ON wallet_transactions(user_id, id DESC);
CREATE TABLE deposits (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  requested_amount NUMERIC(18,6) NOT NULL CHECK (requested_amount > 0),
  pay_amount NUMERIC(18,6) NOT NULL CHECK (pay_amount > 0),
  receiving_address TEXT NOT NULL,
  tx_hash TEXT,
  received_amount NUMERIC(38,18),
  credited_amount NUMERIC(18,6),
  confirmations INT,
  status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending','Verifying','Confirmed','Rejected','Failed')),
  reason TEXT,
  verified_at TIMESTAMPTZ,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Uniqueness is per customer while verifying, so a stranger copying a hash cannot block the real payer.
-- credited_hashes guarantees a hash is credited only once ever.
CREATE UNIQUE INDEX deposits_hash_live ON deposits(user_id, tx_hash) WHERE status IN ('Verifying','Confirmed');
CREATE TABLE credited_hashes (
  tx_hash TEXT PRIMARY KEY,
  deposit_id BIGINT REFERENCES deposits(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE deposit_verification_records (
  id BIGSERIAL PRIMARY KEY,
  deposit_id BIGINT NOT NULL REFERENCES deposits(id),
  outcome TEXT NOT NULL,
  detail TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE promo_redemptions (
  id BIGSERIAL PRIMARY KEY,
  promo_id BIGINT NOT NULL REFERENCES promo_codes(id),
  user_id BIGINT NOT NULL REFERENCES users(id),
  order_id BIGINT NOT NULL UNIQUE REFERENCES orders(id),
  discount NUMERIC(18,6) NOT NULL,
  released BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE referrals (
  referee_id BIGINT PRIMARY KEY REFERENCES users(id),
  referrer_id BIGINT NOT NULL REFERENCES users(id),
  blocked BOOLEAN NOT NULL DEFAULT FALSE,
  flag TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (referee_id <> referrer_id)
);
CREATE TABLE referral_rewards (
  id BIGSERIAL PRIMARY KEY,
  referee_id BIGINT NOT NULL UNIQUE REFERENCES users(id),
  referrer_id BIGINT NOT NULL REFERENCES users(id),
  amount NUMERIC(18,6) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE loyalty_accounts (
  user_id BIGINT PRIMARY KEY REFERENCES users(id),
  points BIGINT NOT NULL DEFAULT 0 CHECK (points >= 0),
  lifetime_points BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE loyalty_transactions (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  points BIGINT NOT NULL,
  remaining BIGINT NOT NULL DEFAULT 0,
  description TEXT NOT NULL,
  reference TEXT NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE support_tickets (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES users(id),
  category TEXT NOT NULL,
  subject TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','Answered','Waiting','Closed')),
  assigned_admin BIGINT REFERENCES admins(id),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE support_messages (
  id BIGSERIAL PRIMARY KEY,
  ticket_id BIGINT NOT NULL REFERENCES support_tickets(id),
  admin_id BIGINT REFERENCES admins(id),
  body TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- user_id NULL = broadcast to everyone.
CREATE TABLE notifications (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT REFERENCES users(id),
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  created_by BIGINT REFERENCES admins(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX notifications_user ON notifications(user_id, id DESC);
CREATE TABLE notification_reads (
  notification_id BIGINT NOT NULL REFERENCES notifications(id),
  user_id BIGINT NOT NULL REFERENCES users(id),
  PRIMARY KEY (notification_id, user_id)
);
CREATE TABLE integration_settings (
  key TEXT PRIMARY KEY,
  value_encrypted TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE integration_events (
  id BIGSERIAL PRIMARY KEY,
  action TEXT NOT NULL,
  ok BOOLEAN NOT NULL,
  code TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE system_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE audit_logs (
  id BIGSERIAL PRIMARY KEY,
  actor_kind TEXT NOT NULL,
  actor_id BIGINT,
  action TEXT NOT NULL,
  target TEXT,
  detail TEXT,
  ip TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'append-only table'; END $$;
CREATE TRIGGER audit_immutable BEFORE UPDATE OR DELETE ON audit_logs FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER ledger_immutable BEFORE UPDATE OR DELETE ON wallet_transactions FOR EACH ROW EXECUTE FUNCTION forbid_change();

INSERT INTO roles VALUES ('super_admin'),('order_manager'),('finance_manager'),('support_manager');
INSERT INTO permissions VALUES ('dashboard.view'),('customers.view'),('customers.manage'),('orders.view'),('orders.manage'),
 ('services.manage'),('deposits.view'),('wallet.manage'),('promos.manage'),('referrals.manage'),('loyalty.manage'),
 ('support.manage'),('notifications.manage'),('integration.manage'),('settings.manage'),('admins.manage'),('logs.view');
INSERT INTO role_permissions SELECT 'super_admin', name FROM permissions;
INSERT INTO role_permissions VALUES
 ('order_manager','dashboard.view'),('order_manager','orders.view'),('order_manager','orders.manage'),('order_manager','services.manage'),('order_manager','customers.view'),
 ('finance_manager','dashboard.view'),('finance_manager','customers.view'),('finance_manager','deposits.view'),('finance_manager','wallet.manage'),('finance_manager','promos.manage'),('finance_manager','orders.view'),
 ('support_manager','dashboard.view'),('support_manager','customers.view'),('support_manager','orders.view'),('support_manager','support.manage');
