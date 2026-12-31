"""Web app serving, access control, Telegram sign-in and bot."""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx2
import pytest

from app.routes import admin as admin_routes
from app.services import push, telegram

TOKEN = "123456:TEST-TOKEN"


@pytest.fixture()
def bot(api):
    api.cfg.telegram_token, api.cfg.telegram_url = TOKEN, "https://app.example"
    calls = []

    def handler(request):
        calls.append((request.url.path.rsplit("/", 1)[1], json.loads(request.content)))
        return httpx2.Response(200, json={"ok": True})

    telegram.transport = httpx2.MockTransport(handler)
    return calls


def init_data(uid=555, token=TOKEN, age=0, **extra):
    data = {"auth_date": str(int(time.time()) - age), "query_id": "q", "signature": "s",
            "user": json.dumps({"id": uid, "first_name": "T"}), **extra}
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def test_pages_routes_and_headers(api):
    for path, marker in (("/", 'src="app.js"'), ("/app.js", "function render"), ("/admin/", 'src="admin.js"'), ("/admin", 'src="admin.js"')):
        r = api.c.get(path)
        assert r.status_code == 200 and marker in r.text, path
    assert api.c.get("/health").json() == {"status": "ok"}
    assert api.c.get("/api/nothing").json()["error"]["code"] == "not_found"
    app_csp = api.c.get("/").headers
    assert "telegram.org" in app_csp["content-security-policy"] and "x-frame-options" not in app_csp
    admin = api.c.get("/admin/").headers
    assert "telegram" not in admin["content-security-policy"] and admin["x-frame-options"] == "DENY"


def test_every_admin_route_requires_admin_login(api):
    customer = api.user()["token"]
    checked = 0
    routes = [r for r in api.c.app.routes if getattr(r, "path", "").startswith("/api/admin/")]
    for r in routes:
        path = r.path.replace("{id}", "1")
        if path in ("/api/admin/login", "/api/admin/refresh"):
            continue
        for method in r.methods - {"HEAD"}:
            for headers in ({}, {"authorization": "Bearer " + customer}):
                res = api.c.request(method, path, headers=headers, json={} if method == "POST" else None)
                assert res.status_code in (401, 403), (method, path, res.status_code)
                checked += 1
    assert checked > 100 and admin_routes


def test_init_data_is_verified(api, bot):
    login = lambda raw: api.post("/api/v1/auth/telegram", {"init_data": raw})  # noqa: E731
    assert login(init_data()).json()["error"]["code"] == "not_linked"
    for raw in ("", "a=b", init_data(token="999:OTHER"), init_data(age=90000), init_data(age=-4000),
                init_data().replace("555", "556"), init_data() + "&auth_date=1", init_data() + "%C3%A9"):
        assert login(raw).status_code == 401, raw


def test_link_sign_in_notify_and_unlink(api, bot):
    a, b = api.user(), api.user()
    assert api.post("/api/v1/telegram/link", {"init_data": init_data()}).status_code == 401
    assert api.post("/api/v1/telegram/link", {"init_data": init_data()}, a["token"]).status_code == 200
    assert api.post("/api/v1/telegram/link", {"init_data": init_data()}, b["token"]).status_code == 409
    token = api.post("/api/v1/auth/telegram", {"init_data": init_data()}).json()["access_token"]
    assert api.get("/api/v1/profile", token).json()["email"] == a["email"]
    assert api.get("/api/admin/me", token).status_code == 401
    api.fund(a, 5)
    push.deliver_notifications(api.cfg)
    assert bot[-1][0] == "sendMessage" and bot[-1][1]["chat_id"] == 555
    assert api.post("/api/v1/profile/password", {"current_password": "password123", "new_password": "password456"}, a["token"]).status_code == 200
    assert api.post("/api/v1/auth/telegram", {"init_data": init_data()}).status_code == 404  # password change unlinks
    api.post("/api/v1/telegram/link", {"init_data": init_data()}, a["token"])
    api.post("/api/v1/telegram/unlink", token=a["token"])
    assert api.sql("SELECT count(*) AS n FROM device_tokens")[0]["n"] == 0


def test_bot_webhook_and_setup(api, bot):
    update = {"message": {"chat": {"id": 555, "type": "private"}, "text": "/start ref_ABC123"}}
    assert api.c.post("/api/telegram/webhook", json=update).status_code == 403
    good = {"x-telegram-bot-api-secret-token": telegram.webhook_secret(api.cfg)}
    assert api.c.post("/api/telegram/webhook", json=update, headers=good).status_code == 200
    button = bot[-1][1]["reply_markup"]["inline_keyboard"][0][0]
    assert button["web_app"]["url"] == "https://app.example/?ref=ABC123"
    api.c.post("/api/telegram/webhook", json={"message": {"chat": {"id": 1, "type": "private"}, "text": "/help"}}, headers=good)
    assert "/start" in bot[-1][1]["text"]
    bot.clear()
    telegram.setup(api.cfg)
    assert [c[0] for c in bot] == ["setWebhook", "setMyCommands", "setChatMenuButton"]
    assert bot[0][1]["url"] == "https://app.example/api/telegram/webhook"


def test_qr_and_signed_file_links(api):
    u, other = api.user(), api.user()
    d = api.post("/api/v1/deposits", {"amount": 20}, u["token"]).json()
    rows = api.get(f"/api/v1/deposits/{d['id']}/qr", u["token"]).json()["rows"]
    assert len(rows) >= 21 and len(rows) == len(rows[0])
    assert api.get(f"/api/v1/deposits/{d['id']}/qr", other["token"]).status_code == 404
    tid = api.post("/api/v1/tickets", {"category": "Order", "subject": "Shot", "message": "file"}, u["token"]).json()["id"]
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    aid = api.c.post(f"/api/v1/tickets/{tid}/attachments", headers={"authorization": "Bearer " + u["token"]}, files={"file": ("a.png", png)}).json()["id"]
    assert api.get(f"/api/v1/attachments/{aid}/link", other["token"]).status_code == 404
    path = api.get(f"/api/v1/attachments/{aid}/link", u["token"]).json()["path"]
    assert api.c.get(path).content == png
    assert api.c.get(path[:-3] + "xxx").status_code == 404
