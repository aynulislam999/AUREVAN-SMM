import json
import threading
import uuid
from decimal import Decimal

import httpx2
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.database import db
from app.services import campaigns, deposits, mailer, orders, push, wallet

H = lambda c: "0x" + c * 64  # noqa: E731


def reseller(api, fund=0, **settings):
    email = f"{uuid.uuid4().hex[:8]}@shop.example"
    assert api.c.post("/reseller", data={"name": "Shop", "email": email}).status_code == 200
    rid = api.sql("SELECT id FROM resellers WHERE email=%s", email)[0]["id"]
    assert api.post(f"/api/admin/resellers/{rid}", {"status": "active", **settings}, api.admin()).status_code == 200
    key = api.post(f"/api/admin/resellers/{rid}/keys", token=api.admin()).json()["key"]
    if fund:
        r = api.post(f"/api/admin/resellers/{rid}/adjust", {"amount": str(fund), "reason": "test funds", "request_id": uuid.uuid4().hex}, api.admin())
        assert r.status_code == 200, r.text
    return rid, key


def v2(api, key, action, **fields):
    api.sql("DELETE FROM rate_limits")
    return api.c.post("/api/v2", data={"key": key, "action": action, **fields}).json()


def add(api, key, sid, **extra):
    return v2(api, key, "add", service=str(sid), link="https://example.com/x", **{"quantity": "1000", **extra})


def bal(api, key):
    return Decimal(v2(api, key, "balance")["balance"])


def test_wholesale_deduction_and_separate_wallet(api):
    sid = api.service()
    rid, key = reseller(api, 100)
    for qty in ("1000", "2500", "1500"):  # $1.50 per 1000
        assert "order" in add(api, key, sid, quantity=qty)
    assert bal(api, key) == Decimal("92.5")
    assert api.sql("SELECT count(*) AS n FROM wallet_transactions")[0]["n"] == 0
    assert api.sql("SELECT count(*) AS n FROM notifications")[0]["n"] == 0  # never broadcast
    listing = v2(api, key, "services")
    assert listing[0]["service"] == sid and "smm-vendor" not in json.dumps(listing)
    oid = api.sql("SELECT id, external_id FROM orders ORDER BY id LIMIT 1")[0]
    status = v2(api, key, "status", order=str(oid["id"]))
    assert status["status"] == "Processing" and oid["external_id"] not in json.dumps(status)


def test_insufficient_balance_duplicates_and_concurrency(api):
    sid = api.service()
    rid, key = reseller(api, 2)
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        api.c.post("/api/v2", data={"key": key, "action": "add", "service": sid, "link": "abcd", "quantity": "1000"}).json())) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum("order" in r for r in results) == 1
    assert sum(r.get("code") == "insufficient_funds" for r in results) == 4
    assert bal(api, key) == Decimal("0.5")
    a = add(api, key, sid, quantity="100", request_id="same-request-1")
    assert add(api, key, sid, quantity="100", request_id="same-request-1") == a
    assert add(api, key, sid, quantity="200", request_id="same-request-1")["code"] == "duplicate"
    assert bal(api, key) == Decimal("0.35")


def test_reseller_isolation_keys_ip_and_limits(api):
    sid = api.service()
    rid, key = reseller(api, 10, daily_order_limit="1")
    _, other = reseller(api, 10)
    oid = str(add(api, key, sid)["order"])
    assert "error" in v2(api, other, "status", order=oid)
    assert "error" in v2(api, other, "cancel", orders=oid)[0]["cancel"]
    assert add(api, key, sid)["code"] == "usage_limit"
    stored = api.sql("SELECT key_hash, prefix FROM reseller_keys WHERE reseller_id=%s", rid)[0]
    assert key not in (stored["key_hash"], stored["prefix"])
    assert key not in api.get(f"/api/admin/resellers/{rid}", api.admin()).text
    new = api.post(f"/api/admin/resellers/{rid}/keys", {"rotate": True}, api.admin()).json()["key"]
    assert v2(api, key, "balance")["code"] == "invalid_key"
    assert "balance" in v2(api, new, "balance")
    api.post(f"/api/admin/resellers/{rid}", {"allowed_ips": "10.0.0.0/8"}, api.admin())
    assert v2(api, new, "balance")["code"] == "ip_not_allowed"
    api.post(f"/api/admin/resellers/{rid}", {"allowed_ips": "", "status": "suspended"}, api.admin())
    assert v2(api, new, "balance")["code"] == "suspended"
    assert v2(api, "nonsense", "balance")["code"] == "invalid_key"


def test_reseller_rate_limit_and_pricing(api):
    sid = api.service()
    rid, key = reseller(api, 10, rate_per_minute="2", markup_percent="10")
    assert v2(api, key, "services")[0]["rate"] == "1.100000"
    api.post(f"/api/admin/resellers/{rid}/prices", {"service_id": sid, "price_per_1000": "1.25"}, api.admin())
    assert v2(api, key, "services")[0]["rate"] == "1.250000"
    api.sql("DELETE FROM rate_limits")
    codes = [api.c.post("/api/v2", data={"key": key, "action": "balance"}).json().get("code") for _ in range(3)]
    assert codes == [None, None, "rate_limited"]


def test_reseller_refund_reconcile_refill_cancel(api):
    sid = api.service()
    rid, key = reseller(api, 10)
    api.provider.mode = "timeout"
    oid = add(api, key, sid)["order"]
    assert bal(api, key) == Decimal("8.5")
    r = api.post(f"/api/admin/orders/{oid}/reconcile", {"not_placed": True}, api.admin())
    assert r.json()["status"] == "Failed", r.text
    assert bal(api, key) == 10
    api.provider.mode = "error"
    bad = add(api, key, sid)["order"]
    assert v2(api, key, "status", order=str(bad))["status"] == "Failed" and bal(api, key) == 10
    api.provider.mode = "ok"
    a = add(api, key, sid)["order"]
    assert v2(api, key, "cancel", orders=str(a)) == [{"order": a, "cancel": 1}]
    ext = api.sql("SELECT external_id FROM orders WHERE id=%s", a)[0]["external_id"]
    api.provider.statuses[ext] = {"status": "Completed", "remains": "0"}
    orders.sync_orders(api.cfg)
    refill = v2(api, key, "refill", order=str(a))["refill"]
    orders.sync_refills(api.cfg)
    assert v2(api, key, "refill_status", refill=str(refill))["status"] in ("Completed", "Pending")
    assert v2(api, key, "multi_status", orders=f"{a},999999")["999999"] == {"error": "Incorrect order ID"}
    with db.transaction() as tx:
        assert wallet.reseller_mismatches(tx) == []


def test_reseller_deposit_and_cross_wallet_duplicate(api):
    rid, key = reseller(api)
    d = v2(api, key, "deposit", amount="20")
    amount = Decimal(d["pay_amount"])
    api.chain.pay(H("a"), amount)
    r = v2(api, key, "deposit_submit", deposit=str(d["deposit"]), tx_hash=H("a"))
    assert r["status"] == "Confirmed", r
    assert bal(api, key) == amount
    assert v2(api, key, "transactions")[0]["type"] == "deposit"
    u = api.user()
    mine = api.post("/api/v1/deposits", {"amount": 20}, u["token"]).json()
    assert api.post(f"/api/v1/deposits/{mine['id']}/submit", {"tx_hash": H("a")}, u["token"]).status_code == 409
    assert api.balance(u) == 0
    assert api.get("/api/admin/deposits", api.admin()).status_code == 200


def test_drip_feed(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    assert api.order(u, sid, qty=100, runs=3, interval=10).status_code == 422  # not enabled
    api.post(f"/api/admin/services/{sid}", {"drip_feed": True}, api.admin())
    assert api.order(u, sid, qty=100, runs=3, interval=10).status_code == 200
    sent = [c for c in api.provider.calls if c["action"] == "add"][-1]
    assert (sent["quantity"], sent["runs"], sent["interval"]) == ("100", "3", "10")
    assert api.balance(u) == 9.55
    assert api.order(u, sid, qty=9000, runs=3, interval=10).status_code == 422


def test_attachments(api):
    u, other = api.user(), api.user()
    tid = api.post("/api/v1/tickets", {"category": "Order", "subject": "Shot", "message": "see file"}, u["token"]).json()["id"]
    url = f"/api/v1/tickets/{tid}/attachments"
    auth = lambda x: {"authorization": "Bearer " + x}  # noqa: E731
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    r = api.c.post(url, headers=auth(u["token"]), files={"file": ('../../e"vil.exe', png, "text/html")})
    assert r.status_code == 200 and r.json()["filename"] == "e22vil.png", r.text
    aid = r.json()["id"]
    assert api.c.get(f"/api/v1/attachments/{aid}", headers=auth(u["token"])).content == png
    assert api.c.get(f"/api/v1/attachments/{aid}", headers=auth(other["token"])).status_code == 404
    assert api.c.get(f"/api/v1/attachments/{aid}").status_code == 401
    assert api.c.get(f"/api/admin/attachments/{aid}", headers=auth(api.admin())).content == png
    assert api.c.post(url, headers=auth(other["token"]), files={"file": ("a.png", png)}).status_code == 404
    assert api.c.post(url, headers=auth(u["token"]), files={"file": ("a.png", b"<html>")}).status_code == 415
    assert api.c.post(url, headers=auth(u["token"]), files={"file": ("a.png", png + b"0" * (2 * 1024 * 1024))}).status_code == 413


@pytest.fixture()
def fcm(api):
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    api.cfg.firebase_account = json.dumps({"project_id": "p", "client_email": "x@p.example", "private_key": pem})
    sent = []

    def handler(request):
        if "oauth2" in str(request.url):
            return httpx2.Response(200, json={"access_token": "t", "expires_in": 3600})
        token = json.loads(request.content)["message"]["token"]
        if token.startswith("dead"):
            return httpx2.Response(404, json={"error": "UNREGISTERED"})
        sent.append(token)
        return httpx2.Response(200, json={})

    push.transport = httpx2.MockTransport(handler)
    return sent


def test_push_once_and_invalid_tokens_removed(api, fcm):
    u = api.user()
    for t in ("live-token-" + "a" * 20, "dead-token-" + "b" * 20):
        assert api.post("/api/v1/devices", {"token": t}, u["token"]).status_code == 200
    api.fund(u, 5)
    push.deliver_notifications(api.cfg)
    push.deliver_notifications(api.cfg)
    assert len(fcm) == 1
    assert api.sql("SELECT count(*) AS n FROM device_tokens")[0]["n"] == 1


def test_campaign_schedule_consent_and_no_repeat(api, fcm):
    a, b = api.user(), api.user()
    api.post("/api/v1/profile", {"notifications_enabled": False}, b["token"])
    api.post("/api/v1/devices", {"token": "live-token-" + "c" * 20}, a["token"])
    api.post("/api/v1/profile", {"marketing_email": True}, a["token"])
    api.sql("UPDATE users SET email_verified=TRUE")
    body = {"title": "Sale", "body": "Today only", "segment": "all", "inapp": True, "push": True, "email": True}
    r = api.post("/api/admin/campaigns", {**body, "action": "schedule", "scheduled_at": "2099-01-01 00:00"}, api.admin())
    assert r.status_code == 200, r.text
    campaigns.run(api.cfg)
    assert fcm == [] and mailer.outbox == []
    api.sql("UPDATE campaigns SET scheduled_at=now() - interval '1 minute'")
    campaigns.run(api.cfg)
    campaigns.run(api.cfg)  # a restart runs the same job again
    push.deliver_notifications(api.cfg)
    assert len(fcm) == 1 and len(mailer.outbox) == 1
    assert len(api.get("/api/v1/notifications", a["token"]).json()["items"]) == 1
    assert api.get("/api/v1/notifications", b["token"]).json()["items"] == []
    row = api.get("/api/admin/campaigns", api.admin()).json()["items"][0]
    assert (row["status"], row["sent"], row["total"]) == ("sent", 3, 3)
    assert api.post("/api/admin/campaigns", {**body, "id": row["id"], "action": "send"}, api.admin()).status_code == 409


def test_campaign_retries_then_fails(api):
    a = api.user()
    api.post("/api/v1/profile", {"marketing_email": True}, a["token"])
    api.sql("UPDATE users SET email_verified=TRUE")
    api.post("/api/admin/campaigns", {"title": "Hi", "body": "There", "email": True, "action": "send"}, api.admin())
    real, mailer.send = mailer.send, lambda *x: False
    try:
        for _ in range(4):
            campaigns.run(api.cfg)
    finally:
        mailer.send = real
    d = api.sql("SELECT status, attempts FROM campaign_deliveries")[0]
    assert (d["status"], d["attempts"]) == ("failed", 3)


def test_admin_pages_and_migration_on_existing_data(api):
    reseller(api, 1)
    for p in ("resellers", "resellers/usage", "campaigns", "integration", "orders", "dashboard"):
        r = api.get("/api/admin/" + p, api.admin())
        assert r.status_code == 200, (p, r.text)
