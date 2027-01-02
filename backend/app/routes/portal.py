"""The signed-in customer's API access (reseller portal) and session list."""
import ipaddress
import secrets

from ..core import (ApiError, audit, check_password, email_of, hash_password, integer, password_of, rate_limit,
                    text)
from ..database import db
from ..services import deposits, twofa
from .common import route
from .customer import B, authed, get, post
from .reseller import key_hash

ORDERS = ("SELECT id, service_name, quantity, charge, refunded, status, created_at FROM orders "
          "WHERE reseller_id=%s ORDER BY id DESC LIMIT 50")


def _mine(tx, uid, active=False):
    r = tx.one("SELECT r.*, w.balance FROM resellers r JOIN reseller_wallets w ON w.reseller_id=r.id WHERE r.user_id=%s", uid)
    if not r:
        raise ApiError(404, "no_api_access", "You do not have API access yet")
    if active and r["status"] != "active":
        raise ApiError(403, "not_active", "Your API access is not active")
    return r


def _confirm(tx, req, uid):
    if not check_password(str(req.body.get("password", ""))[:128], tx.val("SELECT password_hash FROM users WHERE id=%s", uid)):
        raise ApiError(403, "bad_password", "Enter your account password")


def overview(tx, req, uid):
    u = tx.one("SELECT email, email_verified FROM users WHERE id=%s", uid)
    # An earlier application is linked only when the customer has proved they own the address.
    if u["email_verified"]:
        tx.all("UPDATE resellers SET user_id=%s WHERE email=%s AND user_id IS NULL "
               "AND NOT EXISTS (SELECT 1 FROM resellers WHERE user_id=%s)", uid, u["email"], uid)
    r = tx.one("SELECT r.*, w.balance FROM resellers r JOIN reseller_wallets w ON w.reseller_id=r.id WHERE r.user_id=%s", uid)
    if not r:
        return {"status": "none"}
    rid = r["id"]
    totals = tx.one("SELECT count(*) AS orders, COALESCE(SUM(charge-refunded),0) AS spending FROM orders "
                    "WHERE reseller_id=%s AND status<>'Failed'", rid)
    return {
        "status": r["status"], "name": r["name"], "balance": r["balance"], "allowed_ips": r["allowed_ips"],
        "rate_per_minute": r["rate_per_minute"], "daily_order_limit": r["daily_order_limit"],
        "daily_spend_limit": r["daily_spend_limit"], "total_orders": totals["orders"], "total_spending": totals["spending"],
        "keys": tx.all("SELECT id, prefix, created_at, last_used_at, revoked_at FROM reseller_keys WHERE reseller_id=%s ORDER BY id DESC LIMIT 10", rid),
        "usage": tx.all("SELECT day::text AS day, SUM(calls) AS calls, SUM(errors) AS errors FROM reseller_usage "
                        "WHERE reseller_id=%s AND day > CURRENT_DATE - 14 GROUP BY day ORDER BY day", rid),
        "orders": tx.all(ORDERS, rid),
        "transactions": tx.all("SELECT type, amount, balance_after, description, created_at FROM reseller_transactions "
                               "WHERE reseller_id=%s ORDER BY id DESC LIMIT 50", rid),
        "requests": tx.all("SELECT action, ok, code, ip, created_at FROM reseller_requests WHERE reseller_id=%s ORDER BY id DESC LIMIT 50", rid),
        "deposits": tx.all("SELECT id, pay_amount, status, created_at FROM deposits WHERE reseller_id=%s ORDER BY id DESC LIMIT 20", rid),
    }


def apply(tx, req, uid):
    rate_limit(f"api-apply:{uid}", 5, 3600)
    u = tx.one("SELECT email FROM users WHERE id=%s", uid)
    mine = tx.one("SELECT id, status FROM resellers WHERE user_id=%s", uid)
    if mine and mine["status"] == "pending":
        # Applications made before access became instant. Suspended and rejected accounts stay blocked.
        tx.all("UPDATE resellers SET status='active' WHERE id=%s", mine["id"])
        audit(tx, "user", uid, "reseller.activate", mine["id"], None, req.ip)
        return {"status": "active"}
    if mine or tx.one("SELECT 1 AS x FROM resellers WHERE email=%s", u["email"]):
        raise ApiError(409, "exists", "An application already exists for this email. Contact support if you cannot see it.")
    rid = tx.val("INSERT INTO resellers(name,email,website,description,user_id,status) VALUES (%s,%s,%s,%s,%s,'active') RETURNING id",
                 text(req.body, "name", 2, 80), u["email"], text(req.body, "website", 0, 200),
                 text(req.body, "description", 0, 1000), uid)
    tx.all("INSERT INTO reseller_wallets(reseller_id) VALUES (%s)", rid)
    audit(tx, "user", uid, "reseller.apply", rid, None, req.ip)
    return {"status": "active"}


def key_create(tx, req, uid):
    rate_limit(f"api-key:{uid}", 10, 3600)
    r = _mine(tx, uid, active=True)
    _confirm(tx, req, uid)
    tx.all("SELECT id FROM resellers WHERE id=%s FOR UPDATE", r["id"])
    if req.body.get("rotate") is True:
        tx.all("UPDATE reseller_keys SET revoked_at=now() WHERE reseller_id=%s AND revoked_at IS NULL", r["id"])
    if tx.val("SELECT count(*) FROM reseller_keys WHERE reseller_id=%s AND revoked_at IS NULL", r["id"]) >= 3:
        raise ApiError(409, "too_many", "Revoke a key first (maximum 3 active)")
    key = "aur_" + secrets.token_urlsafe(32)
    tx.all("INSERT INTO reseller_keys(reseller_id,prefix,key_hash) VALUES (%s,%s,%s)", r["id"], key[:10], key_hash(key))
    audit(tx, "user", uid, "reseller.key_create", r["id"], key[:10], req.ip)
    return {"key": key}


def key_revoke(tx, req, uid):
    r = _mine(tx, uid)
    _confirm(tx, req, uid)
    tx.all("UPDATE reseller_keys SET revoked_at=now() WHERE id=%s AND reseller_id=%s AND revoked_at IS NULL",
           int(req.path["id"]) if req.path["id"].isdigit() else 0, r["id"])
    audit(tx, "user", uid, "reseller.key_revoke", r["id"], req.path["id"], req.ip)
    return {"ok": True}


def ips(tx, req, uid):
    r = _mine(tx, uid, active=True)
    _confirm(tx, req, uid)
    value = text(req.body, "allowed_ips", 0, 1000)
    try:
        [ipaddress.ip_network(x.strip(), strict=False) for x in value.split(",") if x.strip()]
    except ValueError:
        raise ApiError(422, "invalid", "Use IP addresses or CIDR ranges, comma separated")
    tx.all("UPDATE resellers SET allowed_ips=%s WHERE id=%s", value, r["id"])
    audit(tx, "user", uid, "reseller.ips", r["id"], value[:300], req.ip)
    return {"allowed_ips": value}


def _id(req):
    return int(req.path["id"]) if req.path["id"].isdigit() and len(req.path["id"]) < 16 else 0


def deposit_create(req):
    with db.transaction() as tx:
        uid = req.uid
        rid = _mine(tx, uid, active=True)["id"]
    rate_limit(f"deposit:r{rid}", 20, 3600)
    return deposits.create(req.cfg, None, req.body.get("amount"), reseller_id=rid)


def deposit_submit(req):
    with db.transaction() as tx:
        rid = _mine(tx, req.uid, active=True)["id"]
    return deposits.submit(req.cfg, None, _id(req), req.body.get("tx_hash"), reseller_id=rid)


def deposit_get(tx, req, uid):
    return deposits.view(tx, _id(req), None, _mine(tx, uid)["id"])


def deposit_qr(tx, req, uid):
    from reportlab.graphics.barcode import qrencoder
    address = deposit_get(tx, req, uid)["receiving_address"]
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(address)
    code.make()
    size = code.getModuleCount()
    return {"rows": ["".join("1" if code.isDark(r, c) else "0" for c in range(size)) for r in range(size)]}


def sessions(tx, req, uid):
    rows = tx.all("SELECT id, ip, created_at, expires_at FROM sessions WHERE kind='user' AND subject_id=%s "
                  "AND revoked_at IS NULL AND expires_at>now() ORDER BY id DESC LIMIT 30", uid)
    for row in rows:
        row["current"] = str(row["id"]) == str(req.sid)
    return {"items": rows}


def revoke_others(tx, req, uid):
    tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='user' AND subject_id=%s AND id<>%s AND revoked_at IS NULL", uid, req.sid)
    return {"ok": True}


def outside_transaction(fn):
    """Authenticate first, then run without holding a transaction (the handler calls the blockchain)."""
    def check(tx, req, uid):
        req.uid = uid
    first = authed(check)

    def handler(req):
        first(req)
        return fn(req)
    return handler


P = "/reseller"
# ---------- account security ----------
def _me(tx, uid):
    return tx.one("SELECT * FROM users WHERE id=%s FOR UPDATE", uid)


def _reauth(tx, uid, body):
    u = _me(tx, uid)
    if not u["password_set"]:
        raise ApiError(409, "no_password", "Set an email and password first")
    rate_limit(f"confirm:{uid}", 10, 900)
    if not check_password(str(body.get("password") or "")[:128], u["password_hash"]):
        raise ApiError(403, "bad_password", "Password is incorrect")
    return u


def security(tx, req, uid):
    u = tx.one("SELECT totp_enabled, password_set FROM users WHERE id=%s", uid)
    u["recovery_codes_left"] = tx.val("SELECT count(*) FROM recovery_codes WHERE kind='user' AND subject_id=%s", uid)
    u["logins"] = tx.all("SELECT ok, method, ip, agent, created_at FROM login_events WHERE kind='user' AND subject_id=%s "
                         "ORDER BY id DESC LIMIT 30", uid)
    return u


def twofa_setup(tx, req, uid):
    return twofa.begin(tx, req.cfg, "user", _reauth(tx, uid, req.body))


def twofa_enable(tx, req, uid):
    result = twofa.enable(tx, req.cfg, "user", _me(tx, uid), req.body.get("code"))
    tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='user' AND subject_id=%s AND id<>%s", uid, req.sid)
    audit(tx, "user", uid, "user.2fa_on", uid, ip=req.ip)
    return result


def twofa_disable(tx, req, uid):
    u = _reauth(tx, uid, req.body)
    twofa.require(tx, req.cfg, "user", u, req.body.get("code"), req.ip)
    twofa.remove(tx, "user", uid)
    audit(tx, "user", uid, "user.2fa_off", uid, ip=req.ip)
    return {"ok": True}


def credentials(tx, req, uid):
    """For accounts created from Telegram: add a real email and password, once."""
    u = _me(tx, uid)
    if u["password_set"]:
        raise ApiError(409, "set", "This account already has a password")
    email, password = email_of(req.body), password_of(req.body)
    if email.endswith(".invalid") or tx.one("SELECT 1 AS x FROM users WHERE email=%s", email):
        raise ApiError(409, "email_taken", "That email cannot be used")
    tx.all("UPDATE users SET email=%s, password_hash=%s, password_set=TRUE, email_verified=%s WHERE id=%s",
           email, hash_password(password), not req.cfg.require_verification, uid)
    audit(tx, "user", uid, "user.set_credentials", uid, ip=req.ip)
    return {"ok": True}


def favorites(tx, req, uid):
    return {"ids": [r["service_id"] for r in tx.all("SELECT service_id FROM favorites WHERE user_id=%s ORDER BY created_at DESC", uid)]}


def favorite(tx, req, uid):
    sid = integer(req.path["id"], "id", 1)
    if req.body.get("on") is True:
        if not tx.one("SELECT 1 AS x FROM services WHERE id=%s AND enabled", sid):
            raise ApiError(404, "not_found", "This service is not available")
        if tx.val("SELECT count(*) FROM favorites WHERE user_id=%s", uid) >= 100:
            raise ApiError(409, "limit", "You can keep up to 100 favorites")
        tx.all("INSERT INTO favorites(user_id,service_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", uid, sid)
    else:
        tx.all("DELETE FROM favorites WHERE user_id=%s AND service_id=%s", uid, sid)
    return favorites(tx, req, uid)


ROUTES = [
    get("/security", security), post("/security/2fa/setup", twofa_setup), post("/security/2fa/enable", twofa_enable),
    post("/security/2fa/disable", twofa_disable), post("/security/credentials", credentials),
    get("/favorites", favorites), post("/favorites/{id}", favorite),
    get("/sessions", sessions), post("/sessions/revoke-others", revoke_others),
    get(P, overview), post(P + "/apply", apply), post(P + "/keys", key_create), post(P + "/keys/{id}/revoke", key_revoke),
    post(P + "/ips", ips),
    route(B + P + "/deposits", "POST", outside_transaction(deposit_create)),
    route(B + P + "/deposits/{id}/submit", "POST", outside_transaction(deposit_submit)),
    get(P + "/deposits/{id}", deposit_get), get(P + "/deposits/{id}/qr", deposit_qr),
]
