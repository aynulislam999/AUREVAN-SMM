"""Pricing priority, price freezing, reseller portal and reports."""
from app.routes import reseller
from app.services import catalog

PW = "correct-horse-battery"


def _service(api, t):
    api.post("/api/admin/integration/sync", token=t)
    sid = api.sql("SELECT id FROM services WHERE external_id='77'")[0]["id"]
    assert api.post(f"/api/admin/services/{sid}", {"enabled": True}, t).status_code == 200
    return sid


def _price(api, u, sid):
    return float(api.get(f"/api/v1/services/{sid}", u["token"]).json()["price_per_1000"])


def _quote(api, u, sid):
    r = api.post("/api/v1/orders/quote", {"service_id": sid, "link": "https://e.com/a", "quantity": 1000}, u["token"])
    assert r.status_code == 200, r.text
    return float(r.json()["total"])


def test_cost_changes_never_move_selling_prices(api):
    t = api.admin()
    sid = _service(api, t)
    before = _price(api, api.user(), sid)
    api.sql("UPDATE services SET cost_per_1000=cost_per_1000*3 WHERE id=%s", sid)
    api.post("/api/admin/integration/sync", token=t)
    api.post("/api/admin/pricing/default", {"markup_percent": 90}, t)
    u = api.user()
    assert _price(api, u, sid) == before
    preview = api.post("/api/admin/pricing/recalculate", {}, t).json()
    assert preview["count"] >= 1 and _price(api, u, sid) == before
    api.post("/api/admin/pricing/recalculate", {"apply": True}, t)
    assert _price(api, u, sid) > before


def test_price_priority_individual_group_default(api):
    t = api.admin()
    sid = _service(api, t)
    u, other = api.user(), api.user()
    r = api.post(f"/api/admin/pricing/services/{sid}", {"mode": "manual", "price": "1.5"}, t)
    assert r.status_code == 200, r.text
    gid = api.post("/api/admin/pricing/groups", {"name": "VIP", "discount_percent": 10}, t).json()["items"][0]["id"]
    api.post(f"/api/admin/pricing/users/{u['id']}", {"group_id": gid}, t)
    assert _quote(api, u, sid) == 1.35 and _quote(api, other, sid) == 1.5
    api.post(f"/api/admin/pricing/groups/{gid}/prices", {"service_id": sid, "price": "1.3"}, t)
    assert _quote(api, u, sid) == 1.3
    api.post(f"/api/admin/pricing/users/{u['id']}", {"service_id": sid, "price": "1.2"}, t)
    assert _quote(api, u, sid) == 1.2 and _price(api, u, sid) == 1.2 and _quote(api, other, sid) == 1.5
    assert api.get("/api/admin/pricing/history", t).json()["items"]
    assert "cost" not in api.get(f"/api/v1/services/{sid}", u["token"]).text
    assert api.get("/api/admin/pricing", u["token"]).status_code == 401


def test_portal_keys_api_pricing_and_logs(api):
    t = api.admin()
    sid = _service(api, t)
    u = api.user()
    assert api.get("/api/v1/reseller", u["token"]).json()["status"] == "none"
    assert api.post("/api/v1/reseller/apply", {"name": "Shop"}, u["token"]).status_code == 200
    rid = api.sql("SELECT id FROM resellers")[0]["id"]
    assert api.post("/api/v1/reseller/keys", {"password": "password123"}, u["token"]).status_code == 403
    api.post(f"/api/admin/resellers/{rid}", {"status": "active"}, t)
    assert api.post("/api/v1/reseller/keys", {"password": "wrong"}, u["token"]).status_code == 403
    r = api.post("/api/v1/reseller/keys", {"password": "password123"}, u["token"])
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert key not in api.get("/api/v1/reseller", u["token"]).text
    gid = api.post("/api/admin/pricing/groups", {"name": "Resellers", "discount_percent": 0}, t).json()["items"][0]["id"]
    api.post(f"/api/admin/pricing/groups/{gid}/prices", {"service_id": sid, "price": "1.1"}, t)
    api.post(f"/api/admin/pricing/resellers/{rid}", {"group_id": gid}, t)
    listing = reseller.handle(api.cfg, {"key": key, "action": "services"}, "203.0.113.5")
    assert float(listing[0]["rate"]) == 1.1 and "cost" not in listing[0]
    reseller.handle(api.cfg, {"key": key, "action": "nope"}, "203.0.113.5")
    logs = api.get("/api/admin/api-logs?errors=true", t).json()["items"]
    assert logs and logs[0]["code"] == "unknown_action"
    other = api.user()
    assert api.post("/api/v1/reseller/keys/1/revoke", {"password": "password123"}, other["token"]).status_code == 404
    api.sql("UPDATE users SET status='suspended' WHERE id=%s", u["id"])
    assert reseller.handle(api.cfg, {"key": key, "action": "balance"}, "203.0.113.5")["code"] == "suspended"


def test_sessions_reports_and_health(api):
    t = api.admin()
    u = api.user()
    items = api.get("/api/v1/sessions", u["token"]).json()["items"]
    assert items and items[0]["current"]
    assert api.post("/api/v1/sessions/revoke-others", {}, u["token"]).status_code == 200
    api.sql("UPDATE users SET name='=cmd()' WHERE id=%s", u["id"])
    r = api.get("/api/admin/export/customers", t).json()
    assert "'=cmd()" in r["csv"]
    for path in ("/api/admin/export/orders", "/api/admin/export/deposits", "/api/admin/system-health", "/api/admin/dashboard"):
        assert api.get(path, t).status_code == 200, path
        assert api.get(path).status_code == 401
    assert len(api.get("/api/v1/dashboard", u["token"]).json()["daily_spending"]) == 14


def test_every_api_action_is_documented():
    from pathlib import Path
    docs = (Path(__file__).resolve().parents[2] / "web" / "portal.js").read_text()
    for name in reseller.ACTIONS:
        assert f"'{name}'" in docs, name
