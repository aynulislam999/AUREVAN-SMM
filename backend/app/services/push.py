"""Notification delivery to linked Telegram chats. Inactive until TELEGRAM_BOT_TOKEN is set.

Delivery is at-most-once: a row is marked 'sending' and committed before the network call,
so a crash can lose a message (the in-app notification remains) but never repeat it.
"""
from ..database import db
from . import telegram

def configured(cfg):
    return telegram.configured(cfg)


def send(cfg, token, title, body):
    """Returns 'sent', 'invalid' (the chat is gone) or 'retry'."""
    if not token.startswith("tg:"):
        return "invalid"
    result = telegram.call(cfg, "sendMessage", chat_id=int(token[3:]), text=f"{title}\n{body}")
    return {"ok": "sent", "gone": "invalid"}.get(result, "retry")


def drop_token(device_id):
    with db.transaction() as tx:
        tx.all("DELETE FROM device_tokens WHERE id=%s", device_id)


def deliver_notifications(cfg):
    if not configured(cfg):
        return
    with db.transaction() as tx:
        # Fan out: a personal notification goes to that user's devices, a broadcast to all.
        for n in tx.all("SELECT id, user_id, kind FROM notifications WHERE push_state='pending' ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED"):
            tx.all("INSERT INTO push_deliveries(notification_id,device_id) SELECT %s, d.id FROM device_tokens d JOIN users u ON u.id=d.user_id "
                   "WHERE u.status='active' AND (%s::bigint IS NULL OR u.id=%s) AND (%s <> 'promotion' OR u.notifications_enabled) "
                   "ON CONFLICT DO NOTHING", n["id"], n["user_id"], n["user_id"], n["kind"])
            tx.all("UPDATE notifications SET push_state='queued' WHERE id=%s", n["id"])
    for _ in range(500):
        with db.transaction() as tx:
            job = tx.one("SELECT p.notification_id, p.device_id, p.attempts, d.token, n.title, n.body FROM push_deliveries p "
                         "JOIN device_tokens d ON d.id=p.device_id JOIN notifications n ON n.id=p.notification_id "
                         "WHERE p.status='pending' ORDER BY p.attempts, p.notification_id LIMIT 1 FOR UPDATE OF p SKIP LOCKED")
            if not job:
                return
            tx.all("UPDATE push_deliveries SET status='sending', attempts=attempts+1 WHERE notification_id=%s AND device_id=%s",
                   job["notification_id"], job["device_id"])
        result = send(cfg, job["token"], job["title"], job["body"])
        if result == "invalid":
            drop_token(job["device_id"])
            continue
        status = "sent" if result == "sent" else ("failed" if job["attempts"] >= 2 else "pending")
        with db.transaction() as tx:
            tx.all("UPDATE push_deliveries SET status=%s WHERE notification_id=%s AND device_id=%s",
                   status, job["notification_id"], job["device_id"])
        if status == "pending":
            return  # retry on the next cycle
