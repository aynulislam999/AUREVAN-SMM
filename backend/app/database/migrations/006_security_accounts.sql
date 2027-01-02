-- Additive: two-step sign-in, sign-in history, favorites, bans and Telegram-created accounts.
ALTER TABLE users DROP CONSTRAINT users_status_check;
ALTER TABLE users ADD CONSTRAINT users_status_check CHECK (status IN ('active','suspended','banned'));
ALTER TABLE users ADD COLUMN totp_secret TEXT, ADD COLUMN totp_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN totp_step BIGINT NOT NULL DEFAULT 0, ADD COLUMN password_set BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE admins ADD COLUMN totp_secret TEXT, ADD COLUMN totp_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN totp_step BIGINT NOT NULL DEFAULT 0;
CREATE TABLE recovery_codes (
  kind TEXT NOT NULL CHECK (kind IN ('user','admin')),
  subject_id BIGINT NOT NULL,
  code_hash TEXT NOT NULL,
  PRIMARY KEY (kind, subject_id, code_hash)
);
CREATE TABLE login_events (
  id BIGSERIAL PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('user','admin')),
  subject_id BIGINT NOT NULL,
  ok BOOLEAN NOT NULL,
  method TEXT NOT NULL,
  ip TEXT,
  agent TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX login_events_subject ON login_events(kind, subject_id, id DESC);
CREATE TABLE favorites (
  user_id BIGINT NOT NULL REFERENCES users(id),
  service_id BIGINT NOT NULL REFERENCES services(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, service_id)
);
