-- Additive. Telegram-created accounts, referral labels, force-join chats and platform logos.
ALTER TABLE users ADD COLUMN telegram_signup_id BIGINT, ADD COLUMN signup_ip TEXT;
UPDATE users SET telegram_signup_id = substring(email from '^tg([0-9]+)@telegram\.invalid$')::BIGINT WHERE email ~ '^tg[0-9]+@telegram\.invalid$';
UPDATE users u SET telegram_signup_id = l.telegram_id FROM telegram_links l
  WHERE l.user_id = u.id AND u.telegram_signup_id IS NULL
  AND EXISTS (SELECT 1 FROM audit_logs a WHERE a.action = 'user.register_telegram' AND a.actor_id = u.id);
CREATE TABLE user_devices (
  user_id BIGINT NOT NULL REFERENCES users(id),
  device_hash TEXT NOT NULL,
  PRIMARY KEY (user_id, device_hash)
);
INSERT INTO user_devices(user_id, device_hash) SELECT id, device_hash FROM users WHERE device_hash IS NOT NULL;
CREATE TABLE force_join_chats (
  id BIGSERIAL PRIMARY KEY,
  chat TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE platform_logos (key TEXT PRIMARY KEY, data TEXT NOT NULL);
ALTER TABLE referrals ADD COLUMN tag TEXT NOT NULL DEFAULT 'unique';
UPDATE referrals SET tag = 'same_device' WHERE flag = 'Same device as referrer';
UPDATE referrals SET tag = 'same_email' WHERE flag = 'Same mailbox as referrer';
-- Rewards can now be paid on every spend, not only once per friend.
ALTER TABLE referral_rewards DROP CONSTRAINT referral_rewards_referee_id_key;
ALTER TABLE referral_rewards ADD COLUMN source TEXT;
UPDATE referral_rewards SET source = 'first:' || referee_id;
CREATE UNIQUE INDEX referral_rewards_source ON referral_rewards(source);
CREATE INDEX referral_rewards_referee ON referral_rewards(referee_id);
