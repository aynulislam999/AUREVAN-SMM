"""Promotional campaigns. One delivery row per (campaign, user, channel) makes repeats impossible."""
from ..database import db
from . import mailer, push

# Consent: promotions need notifications_enabled; promotional email also needs an explicit opt-in.
SEGMENTS = {
    "all": "TRUE",
    "has_ordered": "EXISTS (SELECT 1 FROM orders o WHERE o.user_id=u.id)",
    "never_ordered": "NOT EXISTS (SELECT 1 FROM orders o WHERE o.user_id=u.id)",
    "has_balance": "EXISTS (SELECT 1 FROM wallets w WHERE w.user_id=u.id AND w.balance > 0)",
    "inactive_30_days": "NOT EXISTS (SELECT 1 FROM orders o WHERE o.user_id=u.id AND o.created_at > now() - interval '30 days')",
}
ELIGIBLE = {"inapp": "u.notifications_enabled", "push": "u.notifications_enabled",
            "email": "u.notifications_enabled AND u.marketing_email AND u.email_verified"}


def start_due():
    with db.transaction() as tx:
        for c in tx.all("SELECT * FROM campaigns WHERE status='scheduled' AND scheduled_at <= now() FOR UPDATE SKIP LOCKED"):
            for channel in c["channels"].split(","):
                tx.all("INSERT INTO campaign_deliveries(campaign_id,user_id,channel) SELECT %s, u.id, %s FROM users u "
                       f"WHERE u.status='active' AND {SEGMENTS[c['segment']]} AND {ELIGIBLE[channel]} ON CONFLICT DO NOTHING",
                       c["id"], channel)
            tx.all("UPDATE campaigns SET status='sending' WHERE id=%s", c["id"])


def _send(cfg, job):
    """Returns (status, error). 'pending' means try again."""
    if job["channel"] == "inapp":
        with db.transaction() as tx:
            # push_state 'skip': the push channel is chosen separately.
            tx.all("INSERT INTO notifications(user_id,kind,title,body,push_state) VALUES (%s,'promotion',%s,%s,'skip')",
                   job["user_id"], job["title"], job["body"])
        return "sent", None
    if job["channel"] == "email":
        body = job["body"] + "\n\nYou receive this because you opted in. You can turn it off in the app under Settings."
        if mailer.send(cfg, job["email"], job["title"], body):
            return "sent", None
        return "pending", "email not accepted"
    with db.transaction() as tx:
        devices = tx.all("SELECT id, token FROM device_tokens WHERE user_id=%s", job["user_id"])
    results = []
    for d in devices:
        results.append(push.send(cfg, d["token"], job["title"], job["body"]))
        if results[-1] == "invalid":
            push.drop_token(d["id"])
    if "sent" in results:
        return "sent", None
    if "retry" in results:
        return "pending", "push service error"
    return "skipped", "no registered device"


def run(cfg, batch=300):
    start_due()
    tried = []
    for _ in range(batch):
        with db.transaction() as tx:
            rows = tx.all("SELECT d.campaign_id, d.user_id, d.channel, d.attempts, c.title, c.body, u.email, "
                          "u.notifications_enabled AND (d.channel <> 'email' OR u.marketing_email) AND u.status='active' AS allowed "
                          "FROM campaign_deliveries d JOIN campaigns c ON c.id=d.campaign_id JOIN users u ON u.id=d.user_id "
                          "WHERE d.status='pending' AND c.status='sending' ORDER BY d.attempts, d.campaign_id, d.user_id LIMIT 20 "
                          "FOR UPDATE OF d SKIP LOCKED")
            # One attempt per delivery per cycle.
            job = next((r for r in rows if (r["campaign_id"], r["user_id"], r["channel"]) not in tried), None)
            if not job:
                break
            key = (job["campaign_id"], job["user_id"], job["channel"])
            tried.append(key)
            tx.all("UPDATE campaign_deliveries SET status='sending', attempts=attempts+1 WHERE campaign_id=%s AND user_id=%s AND channel=%s", *key)
        status, error = _send(cfg, job) if job["allowed"] else ("skipped", "preference changed")
        if status == "pending" and job["attempts"] >= 2:
            status = "failed"
        with db.transaction() as tx:
            tx.all("UPDATE campaign_deliveries SET status=%s, error=%s WHERE campaign_id=%s AND user_id=%s AND channel=%s", status, error, *key)
    with db.transaction() as tx:
        tx.all("UPDATE campaigns c SET status='sent' WHERE status='sending' AND NOT EXISTS "
               "(SELECT 1 FROM campaign_deliveries d WHERE d.campaign_id=c.id AND d.status IN ('pending','sending'))")
