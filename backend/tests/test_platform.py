import re
import threading
from decimal import Decimal

from app.services import mailer, orders, wallet
from app.database import db

H = lambda c: "0x" + c * 64  # noqa: E731


# ---------- authentication ----------
def test_register_login_refresh_logout(api):
    u = api.user()
    assert api.post("/api/v1/auth/login", {"email": u["email"], "password": "password123"}).status_code == 200
    assert api.post("/api/v1/auth/login", {"email": u["email"], "password": "wrong-password"}).status_code == 401
    assert api.post("/api/v1/auth/register", {"email": u["email"], "password": "password123"}).status_code == 409
    assert api.sql("SELECT password_hash FROM users")[0]["password_hash"].startswith("scrypt$")
    r = api.post("/api/v1/auth/refresh", {"refresh_token": u["refresh"]})
    assert r.status_code == 200
    # replaying the rotated token revokes the whole session
    assert api.post("/api/v1/auth/refresh", {"refresh_token": u["refresh"]}).status_code == 401
    assert api.get("/api/v1/wallet", r.json()["access_token"]).status_code == 401
    t = api.user()
    assert api.post("/api/v1/auth/logout", token=t["token"]).status_code == 200
    assert api.get("/api/v1/wallet", t["token"]).status_code == 401


def test_password_reset(api):
    u = api.user()
    assert api.post("/api/v1/auth/forgot-password", {"email": u["email"]}).status_code == 200
    code = re.search(r"\b\d{8}\b", mailer.outbox[-1][2]).group()
    bad = {"email": u["email"], "code": "00000000" if code != "00000000" else "11111111", "password": "newpassword1"}
    assert api.post("/api/v1/auth/reset-password", bad).status_code == 422
    assert api.post("/api/v1/auth/reset-password", {**bad, "code": code}).status_code == 200
    assert api.get("/api/v1/wallet", u["token"]).status_code == 401
    assert api.post("/api/v1/auth/login", {"email": u["email"], "password": "newpassword1"}).status_code == 200
    assert api.post("/api/v1/auth/reset-password", {**bad, "code": code}).status_code == 422


def test_token_and_permission_checks(api):
    u = api.user()
    assert api.get("/api/v1/wallet").status_code == 401
    assert api.get("/api/v1/wallet", "garbage").status_code == 401
    assert api.get("/api/admin/customers", u["token"]).status_code == 401
    assert api.get("/api/v1/wallet", api.admin()).status_code == 401
    assert api.post("/api/admin/admins", {"email": "s@example.com", "password": "support-password-1", "role": "support_manager"}, api.admin()).status_code == 200
    s = api.post("/api/admin/login", {"email": "s@example.com", "password": "support-password-1"}).json()["access_token"]
    assert api.get("/api/admin/tickets", s).status_code == 200
    assert api.get("/api/admin/settings", s).status_code == 403
    assert api.post(f"/api/admin/customers/{u['id']}/adjust", {"amount": "5", "reason": "no right", "request_id": "x" * 10}, s).status_code == 403


def test_admin_lockout(api):
    for _ in range(5):
        assert api.post("/api/admin/login", {"email": "owner@example.com", "password": "nope-nope-nope"}).status_code == 401
    assert api.post("/api/admin/login", {"email": "owner@example.com", "password": "correct-horse-battery"}).status_code == 401


# ---------- orders ----------
def test_valid_order_and_privacy(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    r = api.order(u, sid)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Processing"
    assert api.balance(u) == 8.5  # 1000 x $1.00 cost + 50% markup
    customer = api.get("/api/v1/services", u["token"]).text + r.text
    admin = api.get("/api/admin/services", api.admin()).text + api.get("/api/admin/integration", api.admin()).text
    for secret in ("smm-vendor", "KEY-123", "external_id"):
        assert secret not in customer and secret not in admin
    # Provider details are for administrators only.
    for field in ("provider_service_id", "provider_name", "provider_category", "cost_per_1000"):
        assert field not in customer and field in admin


def test_order_validation(api):
    sid, u = api.service(), api.user()
    api.fund(u, 1)
    assert api.order(u, sid, qty=5).status_code == 422
    assert api.order(u, sid, qty=20000).status_code == 422
    assert api.order(u, sid, qty=1000).status_code == 402
    assert api.order(u, 99999).status_code == 404
    other = api.sql("SELECT id FROM services WHERE external_id='78'")[0]["id"]
    assert api.post(f"/api/admin/services/{other}", {"enabled": True}, api.admin()).status_code == 409
    assert api.balance(u) == 1
    assert not [c for c in api.provider.calls if c["action"] == "add"]


def test_duplicate_order_prevented(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    a, b = api.order(u, sid, key="samekey-123"), api.order(u, sid, key="samekey-123")
    assert a.json()["id"] == b.json()["id"]
    assert api.order(u, sid, qty=500, key="samekey-123").status_code == 409
    assert api.balance(u) == 8.5
    assert len([c for c in api.provider.calls if c["action"] == "add"]) == 1


def test_concurrent_submissions_cannot_overspend(api):
    sid, u = api.service(), api.user()
    api.fund(u, 2)  # enough for exactly one order
    results = []
    threads = [threading.Thread(target=lambda: results.append(api.order(u, sid).status_code)) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 402, 402, 402, 402]
    assert api.balance(u) == 0.5


def test_provider_rejection_refunds_without_leaking(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    for mode in ("error", "down"):
        api.provider.mode = mode
        r = api.order(u, sid)
        assert r.json()["status"] == "Failed" and "SECRET-PROVIDER-TEXT" not in r.text
    assert api.balance(u) == 10


def test_timeout_is_not_resubmitted_and_can_be_reconciled(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    api.provider.mode = "timeout"
    r = api.order(u, sid, key="timeout-key-1")
    assert r.json()["status"] == "Pending" and api.balance(u) == 8.5
    api.order(u, sid, key="timeout-key-1")
    orders.sync_orders(api.cfg)
    assert len([c for c in api.provider.calls if c["action"] == "add"]) == 1
    oid = r.json()["id"]
    r2 = api.post(f"/api/admin/orders/{oid}/reconcile", {"not_placed": True}, api.admin())
    assert r2.json()["status"] == "Failed", r2.text
    assert api.balance(u) == 10
    assert api.post(f"/api/admin/orders/{oid}/reconcile", {"not_placed": True}, api.admin()).status_code == 409


def test_status_sync_partial_refund_once(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    oid = api.order(u, sid).json()["id"]
    ext = api.sql("SELECT external_id FROM orders WHERE id=%s", oid)[0]["external_id"]
    api.provider.statuses[ext] = {"status": "Partial", "remains": "400", "start_count": "3"}
    orders.sync_orders(api.cfg)
    orders.sync_orders(api.cfg)
    assert api.get(f"/api/v1/orders/{oid}", u["token"]).json()["status"] == "Partial"
    assert api.balance(u) == 9.1
    with db.transaction() as tx:
        assert wallet.mismatches(tx) == []


def test_cancel_refill_and_full_refund(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    a = api.order(u, sid).json()
    assert a["can_cancel"]
    assert api.post(f"/api/v1/orders/{a['id']}/cancel", token=u["token"]).json()["cancel_status"] == "Accepted"
    assert api.balance(u) == 8.5  # no money until the status confirms it
    ext = api.sql("SELECT external_id FROM orders WHERE id=%s", a["id"])[0]["external_id"]
    api.provider.statuses[ext] = {"status": "Canceled"}
    orders.sync_orders(api.cfg)
    assert api.balance(u) == 10
    b = api.order(u, sid).json()
    assert api.post(f"/api/v1/orders/{b['id']}/refill", token=u["token"]).status_code == 409
    ext = api.sql("SELECT external_id FROM orders WHERE id=%s", b["id"])[0]["external_id"]
    api.provider.statuses[ext] = {"status": "Completed", "remains": "0"}
    orders.sync_orders(api.cfg)
    assert api.post(f"/api/v1/orders/{b['id']}/refill", token=u["token"]).status_code == 200
    assert api.post(f"/api/v1/orders/{b['id']}/refill", token=u["token"]).status_code == 409
    orders.sync_refills(api.cfg)
    assert api.get(f"/api/v1/orders/{b['id']}", u["token"]).json()["refills"][0]["status"] == "Completed"


def test_cannot_read_another_users_order(api):
    sid, a, b = api.service(), api.user(), api.user()
    api.fund(a, 10)
    oid = api.order(a, sid).json()["id"]
    assert api.get(f"/api/v1/orders/{oid}", b["token"]).status_code == 404
    assert api.post(f"/api/v1/orders/{oid}/cancel", token=b["token"]).status_code == 404


def test_non_usd_account_needs_rate(api):
    api.provider.currency = "BDT"
    assert api.post("/api/admin/integration/sync", token=api.admin()).status_code == 409
    assert api.post("/api/admin/settings", {"cost_to_usd_rate": "0.008"}, api.admin()).status_code == 200
    assert api.post("/api/admin/integration/sync", token=api.admin()).status_code == 200
    assert api.sql("SELECT cost_per_1000 FROM services WHERE external_id='77'")[0]["cost_per_1000"] == Decimal("0.008")


# ---------- deposits ----------
def _deposit(api, u, amount=20):
    d = api.post("/api/v1/deposits", {"amount": amount}, u["token"])
    assert d.status_code == 200, d.text
    return d.json()["id"], Decimal(d.json()["pay_amount"])


def _submit(api, u, did, h):
    return api.post(f"/api/v1/deposits/{did}/submit", {"tx_hash": h}, u["token"])


def test_valid_deposit_credits_exactly_once(api):
    u = api.user()
    did, amount = _deposit(api, u)
    api.chain.pay(H("a"), amount)
    r = _submit(api, u, did, H("a"))
    assert r.json()["status"] == "Confirmed", r.text
    assert Decimal(str(api.get("/api/v1/wallet", u["token"]).json()["balance"])) == amount
    assert _submit(api, u, did, H("a")).status_code == 409
    other = api.user()
    did2, _ = _deposit(api, other)
    assert _submit(api, other, did2, H("A")).status_code == 409  # same hash, different case


def test_bad_deposits_are_not_credited(api):
    cases = [
        ("1", dict(contract="0x" + "11" * 20), "Rejected"),
        ("2", dict(to="0x" + "22" * 20), "Rejected"),
        ("3", dict(status=0), "Failed"),
    ]
    u = api.user()
    for c, kw, expected in cases:
        did, amount = _deposit(api, u)
        api.chain.pay(H(c), amount, **kw)
        assert _submit(api, u, did, H(c)).json()["status"] == expected
    did, amount = _deposit(api, u)
    api.chain.pay(H("4"), amount - Decimal("1"))
    r = _submit(api, u, did, H("4")).json()
    assert r["status"] == "Rejected" and "less than" in r["reason"]
    assert api.balance(u) == 0
    assert _submit(api, u, did, "0x123").status_code == 422


def test_wrong_network_unknown_hash_and_old_transaction(api):
    u = api.user()
    did, amount = _deposit(api, u)
    api.chain.chain_id = 1
    api.chain.pay(H("5"), amount)
    assert _submit(api, u, did, H("5")).json()["status"] == "Verifying"
    api.chain.chain_id = 56
    did2, amount2 = _deposit(api, u)
    assert _submit(api, u, did2, H("6")).json()["status"] == "Verifying"  # not found yet
    did3, amount3 = _deposit(api, u)
    api.chain.block_time = 1_600_000_000
    api.chain.pay(H("7"), amount3)
    assert _submit(api, u, did3, H("7")).json()["status"] == "Rejected"
    assert api.balance(u) == 0


def test_insufficient_confirmations_then_confirmed(api):
    u = api.user()
    did, amount = _deposit(api, u)
    api.chain.pay(H("8"), amount, block=995)
    assert _submit(api, u, did, H("8")).json()["status"] == "Verifying"
    assert api.balance(u) == 0
    api.chain.head = 1100
    from app.services import deposits
    deposits.verify_pending(api.cfg)
    deposits.verify_pending(api.cfg)
    assert Decimal(str(api.get("/api/v1/wallet", u["token"]).json()["balance"])) == amount


def test_manual_credit_needs_onchain_payment(api):
    u = api.user()
    did, amount = _deposit(api, u)
    _ = api.chain.pay(H("9"), amount - Decimal("0.5"))
    _submit(api, u, did, H("9"))
    url = f"/api/admin/deposits/{did}/manual-credit"
    body = {"amount": str(amount), "reason": "customer sent slightly less"}
    assert api.post(url, body, api.admin()).status_code == 422  # above what arrived
    body["amount"] = str(amount - Decimal("0.5"))
    assert api.post(url, body, api.admin()).status_code == 200
    assert api.post(url, body, api.admin()).status_code == 409
    assert api.sql("SELECT count(*) AS n FROM audit_logs WHERE action='deposit.manual_credit'")[0]["n"] == 1


# ---------- promo, referral, loyalty ----------
def _promo(api, **kw):
    body = {"code": "SAVE", "kind": "percent", "value": "10", **kw}
    assert api.post("/api/admin/promos", body, api.admin()).status_code == 200


def test_promo_valid_expired_and_limits(api):
    sid, a, b = api.service(), api.user(), api.user()
    api.fund(a, 10)
    api.fund(b, 10)
    _promo(api, usage_limit=1)
    assert api.order(a, sid, promo_code="save").status_code == 200
    assert api.balance(a) == 8.65
    assert api.order(a, sid, promo_code="SAVE").json()["error"]["code"] == "promo_used"
    assert api.order(b, sid, promo_code="SAVE").json()["error"]["code"] == "promo_exhausted"
    _promo(api, code="OLD", expires_at="2020-01-01")
    assert api.order(b, sid, promo_code="OLD").json()["error"]["code"] == "promo_expired"
    _promo(api, code="BIG", min_order="100")
    assert api.order(b, sid, promo_code="BIG").json()["error"]["code"] == "promo_minimum"
    assert api.balance(b) == 10


def test_referral_reward_once_and_self_referral_blocked(api):
    api.post("/api/admin/settings", {"referral_enabled": True, "referral_reward": "1", "loyalty_enabled": True,
                                     "loyalty_points_per_usd": "100"}, api.admin())
    sid = api.service()
    ref = api.user(device_id="phone-1")
    code = api.get("/api/v1/profile", ref["token"]).json()["referral_code"]
    cheat = api.user(device_id="phone-1", referral_code=code)
    friend = api.user(device_id="phone-2", referral_code=code)
    for u in (cheat, friend):
        api.fund(u, 10)
        api.order(u, sid)
        api.order(u, sid)
    for row in api.sql("SELECT external_id FROM orders"):
        api.provider.statuses[row["external_id"]] = {"status": "Completed", "remains": "0"}
    orders.sync_orders(api.cfg)
    orders.sync_orders(api.cfg)
    assert api.balance(ref) == 1
    assert api.get("/api/v1/loyalty", friend["token"]).json()["points"] == 300
    for _ in range(2):
        r = api.post("/api/v1/loyalty/redeem", {"points": 100, "request_id": "abc"}, friend["token"])
        assert r.json()["points"] == 200, r.text
    assert api.balance(friend) == 8


# ---------- admin ----------
def test_wallet_adjustment_audit_and_immutability(api):
    u = api.user()
    body = {"amount": "5", "reason": "goodwill credit", "request_id": "request-0001"}
    for _ in range(2):
        assert api.post(f"/api/admin/customers/{u['id']}/adjust", body, api.admin()).status_code == 200
    assert api.balance(u) == 5
    assert api.post(f"/api/admin/customers/{u['id']}/adjust", {**body, "amount": "-50", "request_id": "request-0002"}, api.admin()).status_code == 402
    assert api.sql("SELECT admin_id FROM wallet_transactions")[0]["admin_id"]
    for table in ("audit_logs", "wallet_transactions"):
        try:
            api.sql(f"DELETE FROM {table}")
            raise AssertionError("delete allowed")
        except AssertionError:
            raise
        except Exception as e:
            assert "append-only" in str(e)


def test_service_management_and_bulk_pricing(api):
    sid, u = api.service(), api.user()
    r = api.post("/api/admin/services/bulk", {"ids": [sid], "changes": {"markup_percent": "100", "markup_fixed": "0.1"}}, api.admin())
    assert r.status_code == 200, r.text
    assert Decimal(api.get(f"/api/v1/services/{sid}", u["token"]).json()["price_per_1000"]) == Decimal("2.1")
    api.post(f"/api/admin/services/{sid}", {"enabled": False}, api.admin())
    assert api.get(f"/api/v1/services/{sid}", u["token"]).status_code == 404


def test_maintenance_mode(api):
    sid, u = api.service(), api.user()
    api.fund(u, 10)
    assert api.post("/api/admin/maintenance", {"enabled": True, "message": "Back soon"}, api.admin()).status_code == 200
    assert api.order(u, sid).status_code == 503
    assert api.post("/api/v1/deposits", {"amount": 5}, u["token"]).status_code == 503
    assert api.get("/api/v1/config").json()["maintenance"] is True
    assert api.get("/api/admin/dashboard", api.admin()).status_code == 200
    api.post("/api/admin/maintenance", {"enabled": False}, api.admin())
    assert api.order(u, sid).status_code == 200


def test_support_suspend_and_every_admin_page(api):
    u = api.user()
    t = api.post("/api/v1/tickets", {"category": "Order", "subject": "Help me", "message": "Where is it?"}, u["token"]).json()
    assert api.post(f"/api/admin/tickets/{t['id']}", {"message": "Checking", "assign_to_me": True}, api.admin()).status_code == 200
    assert api.get(f"/api/v1/tickets/{t['id']}", u["token"]).json()["status"] == "Answered"
    api.post("/api/admin/notifications", {"title": "Hello", "body": "World"}, api.admin())
    for path in ("dashboard", "notifications", "dashboard?days=1", "customers?q=example", f"customers/{u['id']}", "orders?problems=true",
                 "services", "categories", "deposits", "promos", "referrals", "loyalty", "tickets", "settings",
                 "integration", "payment", "admins", "logs?q=admin", "me"):
        r = api.get("/api/admin/" + path, api.admin())
        assert r.status_code == 200, (path, r.text)
    for path in ("dashboard", "categories", "services?q=x&refill=true", "orders?status=Pending&q=%23", "wallet", "transactions",
                 "deposits", "notifications", "tickets", "profile", "referrals", "loyalty"):
        r = api.get("/api/v1/" + path, u["token"])
        assert r.status_code == 200, (path, r.text)
    assert api.post("/api/v1/notifications/read", token=u["token"]).status_code == 200
    assert api.post("/api/admin/loyalty/campaign", {"name": "Launch", "points": 10}, api.admin()).json()["awarded"] == 1
    assert api.post("/api/admin/categories", {"name": "Extra"}, api.admin()).status_code == 200
    api.post(f"/api/admin/customers/{u['id']}", {"status": "suspended"}, api.admin())
    assert api.get("/api/v1/wallet", u["token"]).status_code == 401
    assert api.get("/health").json() == {"status": "ok"}


def test_payment_settings_guard(api):
    body = {"receiving_address": "0x" + "cc" * 20, "password": "wrong"}
    assert api.post("/api/admin/payment", body, api.admin()).status_code == 403
    body["password"] = "correct-horse-battery"
    assert api.post("/api/admin/payment", body, api.admin()).status_code == 200
    bad = {**body, "usdt_contract": "0x" + "11" * 20}
    assert api.post("/api/admin/payment", bad, api.admin()).status_code == 422
    assert api.post("/api/admin/integration", {"api_url": "https://elsewhere.example/api"}, api.admin()).status_code == 405
    assert api.c.post("/api/v1/auth/login", content=b"x" * 40000).status_code == 413


def test_copied_hash_cannot_block_the_real_payer(api):
    victim, thief = api.user(), api.user()
    did, amount = _deposit(api, victim)
    tid, _ = _deposit(api, thief)
    assert _submit(api, thief, tid, H("b")).json()["status"] == "Verifying"  # not mined yet
    assert _submit(api, victim, did, H("b")).json()["status"] == "Verifying"
    api.chain.pay(H("b"), amount)
    from app.services import deposits
    deposits.verify_pending(api.cfg)
    assert Decimal(str(api.get("/api/v1/wallet", victim["token"]).json()["balance"])) == amount
    assert api.balance(thief) == 0


def test_promotions_can_be_switched_off(api):
    u = api.user()
    api.post("/api/admin/notifications", {"kind": "promotion", "title": "Sale", "body": "Today"}, api.admin())
    assert len(api.get("/api/v1/notifications", u["token"]).json()["items"]) == 1
    api.post("/api/v1/profile", {"notifications_enabled": False}, u["token"])
    assert api.get("/api/v1/notifications", u["token"]).json()["items"] == []
    d = api.get("/api/v1/dashboard", u["token"]).json()
    assert d["announcements"] == [] and d["unread_notifications"] == 0
