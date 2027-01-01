-- Additive only. Selling prices become stored values so provider cost changes never move them.
ALTER TABLE services ADD COLUMN selling_price NUMERIC(18,6) CHECK (selling_price >= 0);
ALTER TABLE categories ADD COLUMN markup_percent NUMERIC(9,4) CHECK (markup_percent >= 0);
-- Freeze today's prices (same formula the application used before this migration).
UPDATE services s SET selling_price = COALESCE(s.price_override, CEIL((
  CASE WHEN s.markup_percent IS NULL AND s.markup_fixed IS NULL
       THEN s.cost_per_1000 * (1 + COALESCE((SELECT (value::jsonb #>> '{}')::numeric FROM system_settings WHERE key='default_markup_percent'), 50) / 100)
       ELSE s.cost_per_1000 * (1 + COALESCE(s.markup_percent, 0) / 100) + COALESCE(s.markup_fixed, 0) END) * 1000000) / 1000000);

CREATE TABLE pricing_groups (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  discount_percent NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (discount_percent >= 0 AND discount_percent < 100),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE group_prices (
  group_id BIGINT NOT NULL REFERENCES pricing_groups(id) ON DELETE CASCADE,
  service_id BIGINT NOT NULL REFERENCES services(id),
  price NUMERIC(18,6) NOT NULL CHECK (price > 0),
  PRIMARY KEY (group_id, service_id)
);
CREATE TABLE user_prices (
  user_id BIGINT NOT NULL REFERENCES users(id),
  service_id BIGINT NOT NULL REFERENCES services(id),
  price NUMERIC(18,6) NOT NULL CHECK (price > 0),
  PRIMARY KEY (user_id, service_id)
);
ALTER TABLE users ADD COLUMN pricing_group_id BIGINT REFERENCES pricing_groups(id) ON DELETE SET NULL;
ALTER TABLE resellers ADD COLUMN pricing_group_id BIGINT REFERENCES pricing_groups(id) ON DELETE SET NULL;
ALTER TABLE resellers ADD COLUMN user_id BIGINT UNIQUE REFERENCES users(id);
CREATE TABLE price_history (
  id BIGSERIAL PRIMARY KEY,
  scope TEXT NOT NULL,
  subject_id BIGINT,
  service_id BIGINT REFERENCES services(id),
  old_price NUMERIC(18,6),
  new_price NUMERIC(18,6),
  admin_id BIGINT REFERENCES admins(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE reseller_requests (
  id BIGSERIAL PRIMARY KEY,
  reseller_id BIGINT NOT NULL REFERENCES resellers(id),
  action TEXT NOT NULL,
  ok BOOLEAN NOT NULL,
  code TEXT,
  ip TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX reseller_requests_owner ON reseller_requests(reseller_id, id DESC);
CREATE INDEX orders_created ON orders(created_at);
INSERT INTO permissions VALUES ('pricing.manage');
INSERT INTO role_permissions VALUES ('super_admin','pricing.manage');
-- Provider wording as last synchronised, shown to administrators only.
ALTER TABLE services ADD COLUMN provider_name TEXT NOT NULL DEFAULT '', ADD COLUMN provider_category TEXT NOT NULL DEFAULT '';
