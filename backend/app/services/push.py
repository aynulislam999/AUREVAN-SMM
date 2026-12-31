"""Firebase Cloud Messaging (HTTP v1). Optional: inactive until FIREBASE_SERVICE_ACCOUNT_JSON is set.

Delivery is at-most-once: a row is marked 'sending' and committed before the network call,
so a crash can lose a push (the in-app notification remains) but never repeat it.
"""
import json
import logging
import time

import httpx2
import jwt

from ..database import db

log = logging.getLogger("aurevan.push")
transport = None  # tests set an httpx2.MockTransport here
_token = {"value": None, "expires": 0, "email": None}


def account(cfg):
    try:
        data = json.loads(cfg.firebase_account)
        return data if all(data.get(k) for k in ("project_id", "client_email", "private_key")) else None
    except (ValueError, AttributeError):
        return None


def configured(cfg):
    return account(cfg) is not None


def _access_token(client, a):
    if _token["value"] and _token["email"] == a["client_email"] and _token["expires"] > time.time() + 60:
        return _token["value"]
    now = int(time.time())
    assertion = jwt.encode({"iss": a["client_email"], "scope": "https://www.googleapis.com/auth/firebase.messaging",
                            "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600},
                           a["private_key"], algorithm="RS256")
    r = client.post("https://oauth2.googleapis.com/token",
                    data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    r.raise_for_status()
    _token.update(value=r.json()["access_token"], expires=now + int(r.json().get("expires_in", 3600)), email=a["client_email"])
    return _token["value"]


def send(cfg, token, title, body):
    """Returns 'sent', 'invalid' (token is dead) or 'retry'."""
    a = account(cfg)
    if not a:
        return "retry"
    try:
        with httpx2.Client(timeout=15, transport=transport) as client:
            r = client.post(f"https://fcm.googleapis.com/v1/projects/{a['project_id']}/messages:send",
                            headers={"Authorization": f"Bearer {_access_token(client, a)}"},
                            json={"message": {"token": token, "notification": {"title": title, "body": body},
                                              "android": {"priority": "high"}}})
        if r.status_code == 200:
            return "sent"
        if r.status_code == 404 or "UNREGISTERED" in r.text:
            return "invalid"
        log.warning("push rejected status=%s", r.status_code)
    except Exception as exc:
        log.warning("push failed: %s", type(exc).__name__)
    return "retry"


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
