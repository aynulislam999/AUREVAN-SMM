-- Additive only. One Telegram account per customer and one customer per Telegram account.
CREATE TABLE telegram_links (
  telegram_id BIGINT PRIMARY KEY,
  user_id BIGINT NOT NULL UNIQUE REFERENCES users(id),
  username TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Android (FCM) device tokens can no longer be delivered to; the app was replaced by the web app.
DELETE FROM device_tokens WHERE token NOT LIKE 'tg:%';
