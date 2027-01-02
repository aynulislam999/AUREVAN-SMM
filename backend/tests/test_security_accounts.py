import time

from app.services import twofa
from conftest import ADMIN
from test_web import TOKEN, init_data

PASSWORD = "password123"


def _code(secret, offset=0):
    return twofa.code_at(secret, int(time.time() // 30) + offset)


def test_two_step_sign_in_and_recovery_codes(api):
    u = api.user()
    assert api.post("/api/v1/security/2fa/setup", {"password": "wrong-one"}, u["token"]).status_code == 403
    setup = api.post("/api/v1/security/2fa/setup", {"password": PASSWORD}, u["token"]).json()
    assert setup["uri"].startswith("otpauth://totp/") and setup["rows"]
    stored = api.sql("SELECT totp_secret FROM users WHERE id=%s", u["id"])[0]["totp_secret"]
    assert setup["secret"] not in stored, "secret must be encrypted at rest"
    codes = api.post("/api/v1/security/2fa/enable", {"code": _code(setup["secret"])}, u["token"]).json()["recovery_codes"]
    login = {"email": u["email"], "password": PASSWORD}
    assert api.post("/api/v1/auth/login", login).json()["error"]["code"] == "otp_required"
    # A wrong password never reveals that two-step sign-in is on.
    assert api.post("/api/v1/auth/login", {**login, "password": "nope-nope"}).json()["error"]["code"] == "bad_credentials"
    assert api.post("/api/v1/auth/login", {**login, "otp": "000000x"}).status_code == 403
    fresh = _code(setup["secret"], 1)
    assert api.post("/api/v1/auth/login", {**login, "otp": fresh}).status_code == 200
    assert api.post("/api/v1/auth/login", {**login, "otp": fresh}).json()["error"]["code"] == "bad_otp", "no replay"
    assert api.post("/api/v1/auth/login", {**login, "otp": codes[0]}).status_code == 200
    assert api.post("/api/v1/auth/login", {**login, "otp": codes[0]}).status_code == 403
    info = api.get("/api/v1/security", u["token"]).json()
    assert info["totp_enabled"] and info["recovery_codes_left"] == 7
    assert {r["ok"] for r in info["logins"]} == {True, False}
    # Lost phone and codes: an administrator resets it.
    r = api.post(f"/api/admin/customers/{u['id']}", {"reset_2fa": True}, api.admin())
    assert r.status_code == 200 and not r.json()["totp_enabled"]
    assert api.post("/api/v1/auth/login", login).status_code == 200


def test_admin_two_step_sign_in(api):
    token = api.admin()
    assert api.post("/api/admin/2fa/setup", {"password": "bad"}, token).status_code == 403
    setup = api.post("/api/admin/2fa/setup", {"password": ADMIN[1]}, token).json()
    assert api.post("/api/admin/2fa/enable", {"code": _code(setup["secret"])}, token).status_code == 200
    login = {"email": ADMIN[0], "password": ADMIN[1]}
    assert api.post("/api/admin/login", login).json()["error"]["code"] == "otp_required"
    assert api.post("/api/admin/login", {**login, "otp": _code(setup["secret"], 1)}).status_code == 200


def test_ban_blocks_sign_in_and_api(api):
    u = api.user()
    assert api.post(f"/api/admin/customers/{u['id']}", {"status": "banned"}, api.admin()).status_code == 200
    assert api.get("/api/v1/profile", u["token"]).status_code in (401, 403)
    assert api.post("/api/v1/auth/login", {"email": u["email"], "password": PASSWORD}).status_code == 403
    assert api.post(f"/api/admin/customers/{u['id']}", {"status": "active"}, api.admin()).status_code == 200
    assert api.post("/api/v1/auth/login", {"email": u["email"], "password": PASSWORD}).status_code == 200


def test_favorites_are_private(api):
    sid, a, b = api.service(), api.user(), api.user()
    assert api.post(f"/api/v1/favorites/{sid}", {"on": True}, a["token"]).json()["ids"] == [sid]
    assert api.get("/api/v1/services?favorites=true", a["token"]).json()["items"][0]["favorite"] is True
    assert api.get("/api/v1/services?favorites=true", b["token"]).json()["items"] == []
    assert api.post(f"/api/v1/favorites/{sid}", {"on": False}, a["token"]).json()["ids"] == []
    assert api.post("/api/v1/favorites/999999", {"on": True}, a["token"]).status_code == 404


def test_telegram_one_tap_account(api):
    api.cfg.telegram_token = TOKEN
    data = {"init_data": init_data(9001)}
    assert api.post("/api/v1/auth/telegram", data).json()["error"]["code"] == "not_linked"
    assert api.post("/api/v1/auth/telegram/register", {"init_data": "user=forged&hash=00"}).status_code == 401
    r = api.post("/api/v1/auth/telegram/register", data)
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    assert api.post("/api/v1/auth/telegram/register", data).status_code == 409
    assert api.post("/api/v1/auth/telegram", data).status_code == 200
    profile = api.get("/api/v1/profile", token).json()
    assert profile["email"] == "" and not profile["password_set"]
    # Unlinking now would orphan the account and its balance.
    assert api.post("/api/v1/telegram/unlink", {}, token).status_code == 409
    assert api.post("/api/v1/security/credentials", {"email": "tg@example.com", "password": PASSWORD}, token).status_code == 200
    assert api.post("/api/v1/security/credentials", {"email": "x@example.com", "password": PASSWORD}, token).status_code == 409
    assert api.post("/api/v1/auth/login", {"email": "tg@example.com", "password": PASSWORD}).status_code == 200
    assert api.post("/api/v1/telegram/unlink", {}, token).status_code == 200


def test_automatic_service_sync_runs_once_per_period(api):
    from app.services import catalog
    assert catalog.sync_if_due(api.cfg)["added"] == 2
    assert catalog.sync_if_due(api.cfg) is None
    api.sql("UPDATE integration_events SET created_at = now() - interval '7 hours'")
    assert catalog.sync_if_due(api.cfg)["added"] == 0
