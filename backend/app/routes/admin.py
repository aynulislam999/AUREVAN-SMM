"""Admin API. External service IDs, external order IDs and integration secrets are never returned."""
import json
import re
from datetime import timedelta
from decimal import Decimal

from ..core import (DEFAULTS, DUMMY_HASH, ApiError, audit, authenticate, check_password, dec, email_of, hash_password,
                    integer, new_session, notify, now, password_of, put_setting, rate_limit, rotate_session, set_secret,
                    setting, text)
from ..database import db
from ..services import catalog, deposits, gate, mailer, orders, pricing, provider, push, twofa, wallet
from .common import route

B = "/api/admin"


def _admin(tx, req, permission):
    aid, sid = authenticate(tx, req.cfg, "admin", req.headers.get("authorization"))
    a = tx.one("SELECT id, role, active FROM admins WHERE id=%s", aid)
    if not a or not a["active"]:
        raise ApiError(401, "unauthorized", "Please sign in")
    if permission and not tx.one("SELECT 1 AS x FROM role_permissions WHERE role=%s AND permission=%s", a["role"], permission):
        raise ApiError(403, "forbidden", "You do not have permission for this action")
    req.sid = sid
    return aid


def guarded(permission, fn):
    def handler(req):
        with db.transaction() as tx:
            return fn(tx, req, _admin(tx, req, permission))
    return handler


def networked(permission, fn):
    """For actions that call out: authorise first, then run without an open transaction."""
    def handler(req):
        with db.transaction() as tx:
            aid = _admin(tx, req, permission)
        return fn(req, aid)
    return handler


def _id(req):
    return integer(req.path["id"], "id", 1)


def _log(tx, req, aid, action, target=None, detail=None):
    audit(tx, "admin", aid, action, target, detail, req.ip)


def _page(req):
    limit, offset = req.page()
    return f"LIMIT {limit} OFFSET {offset}"


def _search(req, *columns):
    q = req.query.get("q", "")[:80]
    if not q:
        return "TRUE", []
    pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return "(" + " OR ".join(f"{c}::text ILIKE %s" for c in columns) + ")", [pattern] * len(columns)


# ---------- auth ----------
def login(req):
    email = email_of(req.body)
    password = str(req.body.get("password") or "")[:128]
    rate_limit(f"admin-login:{req.ip}", 15, 900)
    with db.transaction() as tx:
        a = tx.one("SELECT * FROM admins WHERE email=%s", email)
    ok = check_password(password, a["password_hash"] if a else DUMMY_HASH)
    locked = a and a["locked_until"] and a["locked_until"] > now()
    with db.transaction() as tx:
        if not a or not ok or locked or not a["active"]:
            if a and not locked:
                fails = a["failed_logins"] + 1
                tx.all("UPDATE admins SET failed_logins=%s, locked_until=%s WHERE id=%s",
                       0 if fails >= 5 else fails, now() + timedelta(minutes=15) if fails >= 5 else None, a["id"])
            audit(tx, "admin", a["id"] if a else None, "admin.login_failed", email, ip=req.ip)
            result = None
        else:
            a = tx.one("SELECT * FROM admins WHERE id=%s FOR UPDATE", a["id"])
            twofa.require(tx, req.cfg, "admin", a, req.body.get("otp"), req.ip)
            twofa.record(tx, "admin", a["id"], True, "password", req)
            tx.all("UPDATE admins SET failed_logins=0, locked_until=NULL WHERE id=%s", a["id"])
            audit(tx, "admin", a["id"], "admin.login", email, ip=req.ip)
            result = new_session(tx, req.cfg, "admin", a["id"], req.ip, 1)
    if not result:
        raise ApiError(401, "bad_credentials", "Sign in failed. Repeated failures lock the account for 15 minutes.")
    return result


def refresh(req):
    rate_limit(f"admin-refresh:{req.ip}", 120, 900)
    with db.transaction() as tx:
        result = rotate_session(tx, req.cfg, "admin", str(req.body.get("refresh_token") or ""))
        if result and not tx.val("SELECT active FROM admins WHERE id=%s", result.pop("subject_id")):
            result = None
    if not result:
        raise ApiError(401, "unauthorized", "Please sign in again")
    return result


def logout(tx, req, aid):
    tx.all("UPDATE sessions SET revoked_at=now() WHERE id=%s", req.sid)
    _log(tx, req, aid, "admin.logout")
    return {"ok": True}


def me(tx, req, aid):
    a = tx.one("SELECT email, role, totp_enabled FROM admins WHERE id=%s", aid)
    a["permissions"] = [r["permission"] for r in tx.all("SELECT permission FROM role_permissions WHERE role=%s", a["role"])]
    return a


def own_password(tx, req, aid):
    new = password_of(req.body, "new_password")
    if not check_password(str(req.body.get("current_password", ""))[:128], tx.val("SELECT password_hash FROM admins WHERE id=%s", aid)):
        raise ApiError(403, "bad_password", "Current password is incorrect")
    tx.all("UPDATE admins SET password_hash=%s WHERE id=%s", hash_password(new), aid)
    tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='admin' AND subject_id=%s AND id<>%s", aid, req.sid)
    _log(tx, req, aid, "admin.password_change", aid)
    return {"ok": True}


def _own(tx, req, aid):
    a = tx.one("SELECT * FROM admins WHERE id=%s FOR UPDATE", aid)
    if "password" in req.body and not check_password(str(req.body["password"])[:128], a["password_hash"]):
        raise ApiError(403, "bad_password", "Password is incorrect")
    return a


def twofa_setup(tx, req, aid):
    req.body.setdefault("password", "")
    return twofa.begin(tx, req.cfg, "admin", _own(tx, req, aid))


def twofa_enable(tx, req, aid):
    result = twofa.enable(tx, req.cfg, "admin", _own(tx, req, aid), req.body.get("code"))
    tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='admin' AND subject_id=%s AND id<>%s", aid, req.sid)
    _log(tx, req, aid, "admin.2fa_on", aid)
    return result


def twofa_disable(tx, req, aid):
    req.body.setdefault("password", "")
    twofa.require(tx, req.cfg, "admin", _own(tx, req, aid), req.body.get("code"), req.ip)
    twofa.remove(tx, "admin", aid)
    _log(tx, req, aid, "admin.2fa_off", aid)
    return {"ok": True}


# ---------- dashboard ----------
def dashboard(tx, req, aid):
    days = integer(req.query.get("days", 30), "days", 1, 365)
    since = now() - timedelta(days=days)
    status = {r["status"]: r["n"] for r in tx.all("SELECT status, count(*) AS n FROM orders WHERE created_at>=%s GROUP BY status", since)}
    money_row = tx.one("SELECT COALESCE(SUM(charge-refunded),0) AS sales, "
                       "COALESCE(SUM(charge-refunded-cost * CASE WHEN charge=0 THEN 0 ELSE (charge-refunded)/charge END),0) AS margin "
                       "FROM orders WHERE created_at>=%s AND status<>'Failed'", since)
    return {
        "days": days,
        "users": tx.val("SELECT count(*) FROM users"),
        "active_users": tx.val("SELECT count(DISTINCT user_id) FROM orders WHERE created_at>=%s", since),
        "orders": sum(status.values()), "pending": status.get("Pending", 0),
        "processing": status.get("Processing", 0) + status.get("In Progress", 0),
        "completed": status.get("Completed", 0), "canceled": status.get("Canceled", 0),
        "deposits": tx.val("SELECT COALESCE(SUM(amount),0) FROM (SELECT type, amount, created_at FROM wallet_transactions UNION ALL "
                           "SELECT type, amount, created_at FROM reseller_transactions) t WHERE type='deposit' AND created_at>=%s", since),
        "spending": tx.val("SELECT COALESCE(-SUM(amount),0) FROM (SELECT type, amount, created_at FROM wallet_transactions UNION ALL "
                           "SELECT type, amount, created_at FROM reseller_transactions) t WHERE type IN ('order_payment','refund') AND created_at>=%s", since),
        "sales": money_row["sales"], "gross_margin": money_row["margin"].quantize(Decimal("0.000001")),
        "daily": tx.all("SELECT created_at::date::text AS day, count(*) AS orders, COALESCE(SUM(charge-refunded),0) AS sales "
                        "FROM orders WHERE created_at>=%s GROUP BY 1 ORDER BY 1", since),
        "failed": status.get("Failed", 0),
        "provider_cost": money_row["sales"] - money_row["margin"].quantize(Decimal("0.000001")),
        "api_revenue": tx.val("SELECT COALESCE(SUM(charge-refunded),0) FROM orders WHERE reseller_id IS NOT NULL AND status<>'Failed' AND created_at>=%s", since),
        "order_status": status,
        "daily_deposits": tx.all("SELECT created_at::date::text AS day, SUM(amount) AS amount FROM (SELECT type, amount, created_at FROM wallet_transactions UNION ALL "
                                 "SELECT type, amount, created_at FROM reseller_transactions) t WHERE type='deposit' AND created_at>=%s GROUP BY 1 ORDER BY 1", since),
        "needs_review": tx.val("SELECT count(*) FROM orders WHERE sync_problem IS NOT NULL"),
        "ledger_mismatches": len(wallet.mismatches(tx)) + len(wallet.reseller_mismatches(tx)),
        "recent": tx.all("SELECT action, target, actor_kind, created_at FROM audit_logs ORDER BY id DESC LIMIT 12"),
    }


# ---------- customers ----------
def customers(tx, req, aid):
    where, params = _search(req, "u.email", "u.name", "u.id")
    return {"items": tx.all("SELECT u.id, u.email, u.name, u.status, u.can_order, u.can_deposit, w.balance, u.created_at "
                            f"FROM users u JOIN wallets w ON w.user_id=u.id WHERE {where} ORDER BY u.id DESC {_page(req)}", *params)}


def customer(tx, req, aid):
    uid = _id(req)
    u = tx.one("SELECT u.id, u.email, u.name, u.status, u.can_order, u.can_deposit, u.referral_code, u.pricing_group_id, u.totp_enabled, w.balance, u.created_at "
               "FROM users u JOIN wallets w ON w.user_id=u.id WHERE u.id=%s", uid)
    if not u:
        raise ApiError(404, "not_found", "Customer not found")
    u["orders"] = tx.all("SELECT id, service_name, charge, status, created_at FROM orders WHERE user_id=%s ORDER BY id DESC LIMIT 50", uid)
    u["deposits"] = tx.all("SELECT id, pay_amount, status, tx_hash, created_at FROM deposits WHERE user_id=%s ORDER BY id DESC LIMIT 50", uid)
    u["ledger"] = tx.all("SELECT id, type, amount, balance_after, description, admin_id, created_at FROM wallet_transactions WHERE user_id=%s ORDER BY id DESC LIMIT 100", uid)
    u["activity"] = tx.all("SELECT action, target, ip, created_at FROM audit_logs WHERE actor_kind='user' AND actor_id=%s ORDER BY id DESC LIMIT 50", uid)
    u["logins"] = tx.all("SELECT ok, method, ip, agent, created_at FROM login_events WHERE kind='user' AND subject_id=%s ORDER BY id DESC LIMIT 30", uid)
    u["api_access"] = tx.one("SELECT id, status FROM resellers WHERE user_id=%s", uid)
    u["referred"] = tx.all("SELECT u.email, u.name, r.tag, r.blocked, r.flag, r.created_at FROM referrals r JOIN users u ON u.id=r.referee_id WHERE r.referrer_id=%s LIMIT 50", uid)
    return u


def customer_update(tx, req, aid):
    uid = _id(req)
    if not tx.one("SELECT 1 AS x FROM users WHERE id=%s", uid):
        raise ApiError(404, "not_found", "Customer not found")
    if "status" in req.body:
        status = req.body["status"]
        if status not in ("active", "suspended", "banned"):
            raise ApiError(422, "invalid", "status must be active, suspended or banned")
        tx.all("UPDATE users SET status=%s WHERE id=%s", status, uid)
        if status != "active":
            tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='user' AND subject_id=%s", uid)
    if "name" in req.body:
        tx.all("UPDATE users SET name=%s WHERE id=%s", text(req.body, "name", 1, 100), uid)
    if req.body.get("reset_2fa") is True:
        twofa.remove(tx, "user", uid)
        tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='user' AND subject_id=%s", uid)
    for flag in ("can_order", "can_deposit"):
        if flag in req.body:
            tx.all(f"UPDATE users SET {flag}=%s WHERE id=%s", req.body[flag] is True, uid)
    _log(tx, req, aid, "customer.update", uid, json.dumps(req.body)[:300])
    return customer(tx, req, aid)


def adjust(tx, req, aid):
    uid = _id(req)
    amount = dec(req.body.get("amount"), "Amount", Decimal("-100000"), Decimal("100000"))
    reason = text(req.body, "reason", 5, 300)
    kind = req.body.get("kind", "admin_adjustment")
    if kind not in ("admin_adjustment", "refund", "promo_credit") or (kind != "admin_adjustment" and amount <= 0):
        raise ApiError(422, "invalid", "Invalid adjustment type")
    request_id = text(req.body, "request_id", 8, 60)
    if amount == 0:
        raise ApiError(422, "invalid", "Amount cannot be zero")
    if wallet.post(tx, uid, amount, kind, f"admin:{request_id}", reason, aid):
        _log(tx, req, aid, "wallet.adjust", uid, f"{kind} {amount}: {reason}")
        notify(tx, uid, "wallet", "Wallet updated", f"{'+' if amount > 0 else '-'}${abs(amount):.2f}: {reason}")
    return customer(tx, req, aid)


# ---------- orders ----------
ORDER_COLS = ("o.id, COALESCE(u.email, rs.email || ' (reseller)') AS email, o.reseller_id, o.runs, o.interval_minutes, o.service_name, o.target, o.quantity, o.charge, o.refunded, o.cost, o.status, o.submit_state, "
              "o.cancel_status, o.sync_problem, o.created_at, o.synced_at")


def order_list(tx, req, aid):
    where, params = _search(req, "o.id", "u.email", "rs.email", "o.target", "o.service_name")
    if req.query.get("status"):
        where += " AND o.status=%s"
        params.append(req.query["status"][:20])
    if req.query.get("problems") == "true":
        where += " AND (o.sync_problem IS NOT NULL OR o.status='Failed')"
    return {"items": tx.all(f"SELECT {ORDER_COLS} FROM orders o LEFT JOIN users u ON u.id=o.user_id LEFT JOIN resellers rs ON rs.id=o.reseller_id WHERE {where} ORDER BY o.id DESC {_page(req)}", *params)}


def order_get(tx, req, aid):
    o = tx.one(f"SELECT {ORDER_COLS}, o.user_id, o.discount, o.start_count, o.remains, o.refill_eligible, o.cancel_eligible "
               "FROM orders o LEFT JOIN users u ON u.id=o.user_id LEFT JOIN resellers rs ON rs.id=o.reseller_id WHERE o.id=%s", _id(req))
    if not o:
        raise ApiError(404, "not_found", "Order not found")
    o["history"] = tx.all("SELECT status, source, note, created_at FROM order_status_history WHERE order_id=%s ORDER BY id", o["id"])
    o["refills"] = tx.all("SELECT status, created_at FROM refill_requests WHERE order_id=%s ORDER BY id DESC", o["id"])
    return o


def order_action(req, aid):
    oid, action = _id(req), req.path["action"]
    if action == "refresh":
        orders.sync_orders(req.cfg, [oid])
    elif action == "refill":
        orders.request_refill(req.cfg, None, oid)
    elif action == "cancel":
        orders.request_cancel(req.cfg, None, oid)
    elif action == "reconcile":
        ref = str(req.body.get("reference") or "").strip()
        if ref and not ref.isdigit():
            raise ApiError(422, "invalid", "Reference must be a number")
        if not ref and req.body.get("not_placed") is not True:
            raise ApiError(422, "invalid", "Give a reference, or confirm the order was not placed")
        orders.reconcile(req.cfg, aid, oid, ref or None, req.ip)
    elif action == "status":
        status, reason = req.body.get("status"), text(req.body, "reason", 5, 300)
        if status not in ("Processing", "In Progress", "Completed", "Partial", "Canceled", "Failed"):
            raise ApiError(422, "invalid", "Invalid status")
        with db.transaction() as tx:
            o = tx.one("SELECT status, submit_state FROM orders WHERE id=%s FOR UPDATE", oid)
            if not o:
                raise ApiError(404, "not_found", "Order not found")
            if o["status"] in orders.FINAL:
                raise ApiError(409, "final", "A finished order cannot be changed. Use a wallet adjustment.")
            if o["submit_state"] != "accepted":
                raise ApiError(409, "reconcile", "Reconcile this order first")
            remains = integer(req.body["remains"], "remains") if status == "Partial" else None
            orders.set_status(tx, oid, status, "admin", remains, note=reason)
    else:
        raise ApiError(404, "not_found", "Unknown action")
    with db.transaction() as tx:
        _log(tx, req, aid, f"order.{action}", oid, str(req.body.get("reason", ""))[:300])
        return order_get(tx, req, aid)


# ---------- services and categories ----------
def service_list(tx, req, aid):
    where, params = _search(req, "s.display_name", "c.name", "s.id")
    markup = setting(tx, "default_markup_percent")
    provider_view = tx.one("SELECT 1 AS x FROM role_permissions p JOIN admins a ON a.role=p.role "
                           "WHERE a.id=%s AND p.permission IN ('pricing.manage','integration.manage')", aid)
    rows = tx.all(f"SELECT s.*, c.name AS category FROM services s JOIN categories c ON c.id=s.category_id WHERE {where} ORDER BY s.id {_page(req)}", *params)
    for s in rows:
        s["provider_service_id"] = s.pop("external_id")
        if not provider_view:
            for key in ("provider_service_id", "provider_name", "provider_category"):
                s.pop(key)
        s["price_per_1000"] = catalog.price_per_1000(s, markup)
        s["margin_per_1000"] = s["price_per_1000"] - s["cost_per_1000"]
        s["orderable"] = s["service_type"] in catalog.ORDER_FIELDS
    return {"items": rows}


def _service_changes(body):
    changes = {}
    if "display_name" in body:
        changes["display_name"] = text(body, "display_name", 1, 200)
    for key, limit in (("description", 4000), ("delivery_info", 500)):
        if key in body:
            changes[key] = text(body, key, 0, limit)
    for key in ("enabled", "featured", "drip_feed"):
        if key in body:
            changes[key] = body[key] is True
    for key in ("markup_percent", "markup_fixed", "price_override"):
        if key in body:
            v = body[key]
            changes[key] = None if v in (None, "") else dec(v, key, Decimal("0.000001") if key == "price_override" else Decimal(0), Decimal(100000))
    for key in ("min_override", "max_override"):
        if key in body:
            changes[key] = None if body[key] in (None, "") else integer(body[key], key, 1)
    for key in ("sort", "category_id"):
        if key in body:
            changes[key] = integer(body[key], key, 0)
    return changes


def _apply(tx, sid, changes, aid=None):
    s = tx.one("SELECT * FROM services WHERE id=%s FOR UPDATE", sid)
    if not s:
        raise ApiError(404, "not_found", "Service not found")
    if "category_id" in changes and not tx.one("SELECT 1 AS x FROM categories WHERE id=%s", changes["category_id"]):
        raise ApiError(422, "invalid", "Unknown category")
    s.update(changes)
    low, high = catalog.limits(s)
    if low > high:
        raise ApiError(422, "invalid", f"Service {sid}: minimum is above maximum")
    if changes.get("enabled") and s["service_type"] not in catalog.ORDER_FIELDS:
        raise ApiError(409, "unsupported", f"Service {sid} needs input fields the integration does not document, so it cannot be enabled")
    if changes:
        sets = ", ".join(f"{k}=%s" for k in changes)  # keys come only from _service_changes
        tx.all(f"UPDATE services SET {sets}, updated_at=now() WHERE id=%s", *changes.values(), sid)
    # Prices are recalculated only when an administrator edits a pricing field.
    if {"markup_percent", "markup_fixed", "price_override"} & changes.keys():
        pricing.store(tx, sid, aid)


def service_update(tx, req, aid):
    changes = _service_changes(req.body)
    _apply(tx, _id(req), changes, aid)
    _log(tx, req, aid, "service.update", _id(req), json.dumps(req.body)[:500])
    return {"ok": True}


def service_bulk(tx, req, aid):
    ids = req.body.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500:
        raise ApiError(422, "invalid", "Select 1-500 services")
    changes = _service_changes({k: v for k, v in req.body.get("changes", {}).items()
                                if k in ("enabled", "markup_percent", "markup_fixed", "price_override", "category_id", "drip_feed")})
    if not changes:
        raise ApiError(422, "invalid", "Nothing to change")
    for sid in ids:
        _apply(tx, integer(sid, "id", 1), dict(changes), aid)
    _log(tx, req, aid, "service.bulk_update", len(ids), json.dumps(req.body.get("changes"))[:500])
    return {"updated": len(ids)}


def category_list(tx, req, aid):
    return {"items": tx.all("SELECT id, name, sort, active FROM categories ORDER BY sort, name")}


def category_save(tx, req, aid):
    name, sort = text(req.body, "name", 1, 100), integer(req.body.get("sort", 0), "sort")
    active = req.body.get("active", True) is True
    if tx.one("SELECT 1 AS x FROM categories WHERE name=%s AND id<>%s", name, integer(req.body.get("id") or 0, "id")):
        raise ApiError(409, "duplicate", "A category with this name exists")
    if req.body.get("id"):
        tx.all("UPDATE categories SET name=%s, sort=%s, active=%s WHERE id=%s", name, sort, active, integer(req.body["id"], "id"))
    else:
        tx.all("INSERT INTO categories(name,sort,active) VALUES (%s,%s,%s)", name, sort, active)
    _log(tx, req, aid, "category.save", name)
    return category_list(tx, req, aid)


# ---------- deposits ----------
def deposit_list(tx, req, aid):
    where, params = _search(req, "d.tx_hash", "u.email", "rs.email", "d.id")
    if req.query.get("status"):
        where += " AND d.status=%s"
        params.append(req.query["status"][:20])
    return {"items": tx.all("SELECT d.id, d.user_id, d.reseller_id, COALESCE(u.email, rs.email || ' (reseller)') AS email, d.pay_amount, d.received_amount, d.credited_amount, d.tx_hash, d.status, "
                            "d.reason, d.confirmations, d.verified_at, d.created_at FROM deposits d LEFT JOIN users u ON u.id=d.user_id LEFT JOIN resellers rs ON rs.id=d.reseller_id "
                            f"WHERE {where} ORDER BY d.id DESC {_page(req)}", *params)}


def deposit_records(tx, req, aid):
    return {"items": tx.all("SELECT outcome, detail, created_at FROM deposit_verification_records WHERE deposit_id=%s ORDER BY id", _id(req))}


def deposit_reverify(req, aid):
    did = _id(req)
    with db.transaction() as tx:
        d = tx.one("SELECT status, tx_hash, user_id, reseller_id FROM deposits WHERE id=%s FOR UPDATE", did)
        if not d or d["status"] == "Confirmed" or not d["tx_hash"]:
            raise ApiError(409, "not_allowed", "Nothing to verify")
        if tx.one("SELECT 1 AS x FROM deposits WHERE tx_hash=%s AND id<>%s AND (user_id=%s OR reseller_id=%s) AND status IN ('Verifying','Confirmed')",
                  d["tx_hash"], did, d["user_id"], d["reseller_id"]):
            raise ApiError(409, "duplicate_hash", "This hash is attached to another deposit")
        tx.all("UPDATE deposits SET status='Verifying', submitted_at=now(), checked_at=NULL WHERE id=%s", did)
        _log(tx, req, aid, "deposit.reverify", did)
    deposits.verify(req.cfg, did)
    return {"ok": True}


def deposit_manual(tx, req, aid):
    # Deliberately limited to super admins.
    if tx.val("SELECT role FROM admins WHERE id=%s", aid) != "super_admin":
        raise ApiError(403, "forbidden", "Only a Super Admin can approve a manual credit")
    deposits.manual_credit(tx, aid, _id(req), req.body.get("amount"), text(req.body, "reason", 10, 300), req.ip)
    return {"ok": True}


# ---------- promos, referrals, loyalty ----------
def promo_list(tx, req, aid):
    return {"items": tx.all("SELECT p.*, (SELECT count(*) FROM promo_redemptions r WHERE r.promo_id=p.id AND NOT r.released) AS used "
                            f"FROM promo_codes p ORDER BY p.id DESC {_page(req)}")}


def promo_save(tx, req, aid):
    b = req.body
    code = text(b, "code", 3, 40).upper()
    kind = b.get("kind")
    if kind not in ("fixed", "percent"):
        raise ApiError(422, "invalid", "kind must be fixed or percent")
    value = dec(b.get("value"), "value", Decimal("0.000001"), Decimal(100) if kind == "percent" else Decimal(100000))
    def optional(key, fn):
        return None if b.get(key) in (None, "") else fn(b[key])
    values = [kind, value, optional("max_discount", lambda v: dec(v, "max_discount", Decimal(0))),
              dec(b.get("min_order") or 0, "min_order", Decimal(0)),
              optional("usage_limit", lambda v: integer(v, "usage_limit", 1)),
              integer(b.get("per_user_limit") or 1, "per_user_limit", 1),
              optional("user_id", lambda v: integer(v, "user_id", 1)),
              optional("expires_at", str), b.get("active", True) is True]
    if values[6] and not tx.one("SELECT 1 AS x FROM users WHERE id=%s", values[6]):
        raise ApiError(422, "invalid", "Unknown customer ID")
    if values[7]:
        from datetime import datetime, timezone
        try:
            d = datetime.fromisoformat(values[7].replace("Z", "+00:00"))
        except ValueError:
            raise ApiError(422, "invalid", "expires_at must be a date")
        values[7] = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    tx.all("INSERT INTO promo_codes(code,kind,value,max_discount,min_order,usage_limit,per_user_limit,user_id,expires_at,active) "
           "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (code) DO UPDATE SET kind=excluded.kind, value=excluded.value, "
           "max_discount=excluded.max_discount, min_order=excluded.min_order, usage_limit=excluded.usage_limit, "
           "per_user_limit=excluded.per_user_limit, user_id=excluded.user_id, expires_at=excluded.expires_at, active=excluded.active", code, *values)
    _log(tx, req, aid, "promo.save", code, json.dumps(b)[:500])
    return {"ok": True}


def promo_history(tx, req, aid):
    return {"items": tx.all("SELECT u.email, r.order_id, r.discount, r.released, r.created_at FROM promo_redemptions r "
                            "JOIN users u ON u.id=r.user_id WHERE r.promo_id=%s ORDER BY r.id DESC LIMIT 200", _id(req))}


def referral_list(tx, req, aid):
    return {
        "stats": tx.one("SELECT (SELECT count(*) FROM referrals) AS referrals, (SELECT count(*) FROM referrals WHERE blocked) AS blocked, "
                        "(SELECT count(*) FROM referral_rewards) AS rewards, (SELECT COALESCE(SUM(amount),0) FROM referral_rewards) AS paid"),
        "items": tx.all("SELECT r.referee_id, a.email AS referrer, b.email AS referee, b.name, r.tag, r.blocked, r.flag, "
                        "(SELECT sum(amount) FROM referral_rewards w WHERE w.referee_id=r.referee_id) AS amount, r.created_at FROM referrals r "
                        "JOIN users a ON a.id=r.referrer_id JOIN users b ON b.id=r.referee_id "
                        f"ORDER BY r.created_at DESC {_page(req)}")}


def referral_block(tx, req, aid):
    tx.all("UPDATE referrals SET blocked=%s WHERE referee_id=%s", req.body.get("blocked") is True, _id(req))
    _log(tx, req, aid, "referral.block", _id(req), req.body.get("blocked"))
    return {"ok": True}


def loyalty_history(tx, req, aid):
    return {"items": tx.all(f"SELECT u.email, t.points, t.description, t.created_at FROM loyalty_transactions t JOIN users u ON u.id=t.user_id ORDER BY t.id DESC {_page(req)}")}


def loyalty_campaign(tx, req, aid):
    """Award the same bonus points to every active customer, once per campaign name."""
    name = text(req.body, "name", 3, 60)
    points = integer(req.body.get("points"), "points", 1, 100000)
    days = int(setting(tx, "loyalty_expiry_days"))
    expires = now() + timedelta(days=days) if days > 0 else None
    rows = tx.all("INSERT INTO loyalty_transactions(user_id,points,remaining,description,reference,expires_at) "
                  "SELECT id, %s, %s, %s, %s || id, %s FROM users WHERE status='active' ON CONFLICT (reference) DO NOTHING RETURNING user_id",
                  points, points, name, f"campaign:{name}:", expires)
    for r in rows:
        tx.all("UPDATE loyalty_accounts SET points=points+%s, lifetime_points=lifetime_points+%s WHERE user_id=%s", points, points, r["user_id"])
    _log(tx, req, aid, "loyalty.campaign", name, f"{points} points to {len(rows)}")
    return {"awarded": len(rows)}


# ---------- support ----------
def ticket_list(tx, req, aid):
    where, params = _search(req, "t.subject", "u.email", "t.id")
    if req.query.get("status"):
        where += " AND t.status=%s"
        params.append(req.query["status"][:20])
    return {"items": tx.all("SELECT t.id, u.email, t.category, t.subject, t.status, a.email AS assigned, t.updated_at FROM support_tickets t "
                            "JOIN users u ON u.id=t.user_id LEFT JOIN admins a ON a.id=t.assigned_admin "
                            f"WHERE {where} ORDER BY t.updated_at DESC {_page(req)}", *params)}


def ticket_get(tx, req, aid):
    t = tx.one("SELECT t.id, u.email, t.category, t.subject, t.status, t.assigned_admin FROM support_tickets t JOIN users u ON u.id=t.user_id WHERE t.id=%s", _id(req))
    if not t:
        raise ApiError(404, "not_found", "Ticket not found")
    t["attachments"] = tx.all("SELECT id, filename, mime, size, created_at FROM support_attachments WHERE ticket_id=%s ORDER BY id", t["id"])
    t["messages"] = tx.all("SELECT m.body, a.email AS admin, m.created_at FROM support_messages m LEFT JOIN admins a ON a.id=m.admin_id WHERE ticket_id=%s ORDER BY m.id", t["id"])
    return t


def ticket_update(tx, req, aid):
    t = ticket_get(tx, req, aid)
    if req.body.get("message"):
        tx.all("INSERT INTO support_messages(ticket_id,admin_id,body) VALUES (%s,%s,%s)", t["id"], aid, text(req.body, "message", 1, 4000))
        tx.all("UPDATE support_tickets SET status='Answered', updated_at=now() WHERE id=%s", t["id"])
        notify(tx, tx.val("SELECT user_id FROM support_tickets WHERE id=%s", t["id"]), "support", "Support replied", t["subject"])
    if req.body.get("status"):
        if req.body["status"] not in ("Open", "Answered", "Waiting", "Closed"):
            raise ApiError(422, "invalid", "Invalid status")
        tx.all("UPDATE support_tickets SET status=%s, updated_at=now() WHERE id=%s", req.body["status"], t["id"])
    if req.body.get("assign_to_me"):
        tx.all("UPDATE support_tickets SET assigned_admin=%s WHERE id=%s", aid, t["id"])
    _log(tx, req, aid, "ticket.update", t["id"])
    return ticket_get(tx, req, aid)


# ---------- notifications ----------
def notification_list(tx, req, aid):
    return {"items": tx.all(f"SELECT kind, title, body, user_id, created_at FROM notifications WHERE created_by IS NOT NULL ORDER BY id DESC {_page(req)}")}


def notification_send(tx, req, aid):
    kind = req.body.get("kind", "announcement")
    if kind not in ("announcement", "promotion", "maintenance", "system"):
        raise ApiError(422, "invalid", "Invalid type")
    user_id = integer(req.body["user_id"], "user_id", 1) if req.body.get("user_id") else None
    if user_id and not tx.one("SELECT 1 AS x FROM users WHERE id=%s", user_id):
        raise ApiError(422, "invalid", "Unknown customer ID")
    title = text(req.body, "title", 2, 100)
    notify(tx, user_id, kind, title, text(req.body, "body", 2, 1000), aid)
    _log(tx, req, aid, "notification.send", user_id or "all", title)
    return {"ok": True}


# ---------- settings, integration, payment ----------
def settings_get(tx, req, aid):
    return {k: setting(tx, k) for k in DEFAULTS}


def _validate_setting(key, v):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return v is True
    if isinstance(default, int):
        return integer(v, key, 1 if "redeem" in key else 0)
    if key == "loyalty_tiers":
        if not isinstance(v, list) or len(v) > 20:
            raise ApiError(422, "invalid", "loyalty_tiers must be a list")
        return [{"name": text(t, "name", 1, 30), "min_points": integer(t.get("min_points"), "min_points")}
                for t in v if isinstance(t, dict)]
    if key == "support_categories":
        if not isinstance(v, list) or not 1 <= len(v) <= 12:
            raise ApiError(422, "invalid", "support_categories must be a list")
        return [text({"c": c}, "c", 1, 40) for c in v]
    if key == "referral_percent":
        return str(dec(v, key, Decimal(0), Decimal(100)))
    if key in ("maintenance_message", "privacy_policy", "terms", "about", "order_rules", "bot_welcome"):
        return text({key: v}, key, 0, 20000)
    if key == "cost_to_usd_rate" and v in ("", None):
        return ""
    low = Decimal("0.000000001") if key in ("cost_to_usd_rate", "min_deposit") else Decimal(0)
    return str(dec(v, key, low, Decimal(10_000_000)))


def settings_save(tx, req, aid):
    for key, value in req.body.items():
        if key not in DEFAULTS:
            raise ApiError(422, "invalid", f"Unknown setting: {key}")
        put_setting(tx, key, _validate_setting(key, value))
    _log(tx, req, aid, "settings.update", ",".join(req.body)[:200])
    return settings_get(tx, req, aid)


def maintenance(tx, req, aid):
    enabled = req.body.get("enabled") is True
    put_setting(tx, "maintenance", enabled)
    if req.body.get("message"):
        put_setting(tx, "maintenance_message", text(req.body, "message", 3, 500))
    if enabled:
        notify(tx, None, "maintenance", "Maintenance", setting(tx, "maintenance_message"), aid)
    _log(tx, req, aid, "maintenance.on" if enabled else "maintenance.off")
    return {"maintenance": enabled}


def integration_status(tx, req, aid):
    return {"configured": bool(req.cfg.provider_url and req.cfg.provider_key),
            "services": tx.val("SELECT count(*) FROM services WHERE available"),
            "push_configured": push.configured(req.cfg), "email_configured": mailer.configured(req.cfg),
            "devices": tx.val("SELECT count(*) FROM device_tokens"),
            "push_stats": tx.all("SELECT status, count(*) AS n FROM push_deliveries GROUP BY status ORDER BY status"),
            "events": tx.all("SELECT action, ok, code, created_at FROM integration_events ORDER BY id DESC LIMIT 30")}


def integration_check(req, aid):
    try:
        data = provider.call(req.cfg, "balance")
        data = data if isinstance(data, dict) else {}
        return {"connected": True, "balance": str(data.get("balance", ""))[:30], "currency": str(data.get("currency", ""))[:8]}
    except provider.ProviderError as e:
        return {"connected": False, "reason": e.code}


def integration_sync(req, aid):
    result = catalog.sync(req.cfg)
    with db.transaction() as tx:
        _log(tx, req, aid, "integration.sync", detail=json.dumps(result))
    return result


def payment_get(tx, req, aid):
    p = deposits.payment_config(tx, req.cfg)
    return {"receiving_address": p["address"], "network": "BNB Smart Chain (BEP20), chain 56", "usdt_contract": p["contract"],
            "confirmations": p["confirmations"], "rpc_configured": bool(p["rpc"]), "ready": deposits.ready(p),
            "sources": p["sources"], "problems": deposits.problems(p)}


def _super_with_password(tx, req, aid):
    if tx.val("SELECT role FROM admins WHERE id=%s", aid) != "super_admin":
        raise ApiError(403, "forbidden", "Only a Super Admin can change payment settings")
    if not check_password(str(req.body.get("password", ""))[:128], tx.val("SELECT password_hash FROM admins WHERE id=%s", aid)):
        raise ApiError(403, "bad_password", "Enter your password to change payment settings")


def payment_save(tx, req, aid):
    b = req.body
    _super_with_password(tx, req, aid)
    current = deposits.payment_config(tx, req.cfg)
    address = str(b.get("receiving_address") or "").strip()
    changed = []
    # Only real changes are stored, so an untouched form never overrides the Railway variables.
    if address and address != current["address"]:
        if not deposits.ADDRESS.fullmatch(address):
            raise ApiError(422, "invalid", "Receiving address must be a public 0x address (42 characters)")
        set_secret(tx, req.cfg, "receiving_address", address)
        changed.append(f"address={address}")
    rpc = str(b.get("rpc_url") or "").strip()
    if rpc:
        if not rpc.startswith("https://"):
            raise ApiError(422, "invalid", "RPC URL must start with https://")
        set_secret(tx, req.cfg, "rpc_url", rpc[:300])
        changed.append("rpc_url")
    if b.get("confirmations"):
        count = integer(b["confirmations"], "confirmations", 3, 1000)
        if count != current["confirmations"]:
            set_secret(tx, req.cfg, "confirmations", str(count))
            changed.append(f"confirmations={count}")
    if b.get("usdt_contract"):
        if str(b["usdt_contract"]).lower() != deposits.OFFICIAL_USDT:
            raise ApiError(422, "invalid", "Only the official BSC USDT contract is accepted")
        set_secret(tx, req.cfg, "usdt_contract", deposits.OFFICIAL_USDT)
    _log(tx, req, aid, "payment.update", detail=", ".join(changed) or None)
    return payment_get(tx, req, aid)


def payment_reset(tx, req, aid):
    """Removes saved payment values so that the Railway variables apply again."""
    _super_with_password(tx, req, aid)
    for key in deposits.SETTINGS:
        tx.all("DELETE FROM integration_settings WHERE key=%s", key)
    _log(tx, req, aid, "payment.reset")
    return payment_get(tx, req, aid)


def payment_test(req, aid):
    return deposits.diagnose(req.cfg)


# ---------- admins and logs ----------
def admin_list(tx, req, aid):
    return {"items": tx.all("SELECT id, email, role, active, totp_enabled, created_at, "
                            "(SELECT max(created_at) FROM login_events e WHERE e.kind='admin' AND e.subject_id=admins.id) AS last_login FROM admins ORDER BY id"),
            "roles": [r["name"] for r in tx.all("SELECT name FROM roles ORDER BY name")]}


def admin_save(tx, req, aid):
    role = req.body.get("role")
    if not tx.one("SELECT 1 AS x FROM roles WHERE name=%s", role):
        raise ApiError(422, "invalid", "Unknown role")
    active = req.body.get("active", True) is True
    if req.body.get("id"):
        target = integer(req.body["id"], "id", 1)
        if target == aid and (not active or role != "super_admin"):
            raise ApiError(409, "self", "You cannot demote or disable yourself")
        tx.all("UPDATE admins SET role=%s, active=%s WHERE id=%s", role, active, target)
        if req.body.get("password"):
            tx.all("UPDATE admins SET password_hash=%s WHERE id=%s", hash_password(password_of(req.body)), target)
        if req.body.get("reset_2fa") is True and target != aid:
            twofa.remove(tx, "admin", target)
        if target != aid:
            tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='admin' AND subject_id=%s", target)
        _log(tx, req, aid, "admin.update", target, f"{role} active={active}")
    else:
        email = email_of(req.body)
        if len(password_of(req.body)) < 12:
            raise ApiError(422, "invalid", "Administrator passwords need at least 12 characters")
        if tx.one("SELECT 1 AS x FROM admins WHERE email=%s", email):
            raise ApiError(409, "duplicate", "That administrator exists")
        tx.all("INSERT INTO admins(email,password_hash,role,active) VALUES (%s,%s,%s,%s)", email, hash_password(req.body["password"]), role, active)
        _log(tx, req, aid, "admin.create", email, role)
    return admin_list(tx, req, aid)


def logs(tx, req, aid):
    where, params = _search(req, "action", "target", "detail")
    return {"items": tx.all(f"SELECT id, actor_kind, actor_id, action, target, detail, ip, created_at FROM audit_logs WHERE {where} ORDER BY id DESC {_page(req)}", *params)}


# ---------- force join and platform logos ----------
def join_list(tx, req, aid):
    return {"items": tx.all("SELECT id, chat, title, url, active FROM force_join_chats ORDER BY id")}


def join_add(req, aid):
    chat, link = text(req.body, "chat", 2, 100), str(req.body.get("url") or "").strip()[:200]
    title, url = gate.inspect(req.cfg, chat, link)
    with db.transaction() as tx:
        tx.all("INSERT INTO force_join_chats(chat,title,url) VALUES (%s,%s,%s) "
               "ON CONFLICT (chat) DO UPDATE SET title=excluded.title, url=excluded.url, active=TRUE", chat, title, url)
        _log(tx, req, aid, "force_join.add", chat)
    gate.changed(req.cfg)
    return {"ok": True, "title": title}


def join_change(req, aid):
    jid = _id(req)
    with db.transaction() as tx:
        if req.body.get("remove") is True:
            tx.all("DELETE FROM force_join_chats WHERE id=%s", jid)
        else:
            tx.all("UPDATE force_join_chats SET active=%s WHERE id=%s", req.body.get("active") is True, jid)
        _log(tx, req, aid, "force_join.change", jid, json.dumps(req.body)[:100])
    gate.changed(req.cfg)
    return {"ok": True}


def logo_list(tx, req, aid):
    have = {r["key"]: r["data"] for r in tx.all("SELECT key, data FROM platform_logos")}
    return {"items": [{"key": k, "name": n, "logo": have.get(k)} for k, n, _ in catalog.PLATFORMS]}


def logo_save(tx, req, aid):
    key, data = str(req.body.get("key")), str(req.body.get("data") or "")
    if key not in [k for k, _, _ in catalog.PLATFORMS]:
        raise ApiError(422, "invalid", "Unknown platform")
    if not data:
        tx.all("DELETE FROM platform_logos WHERE key=%s", key)
    elif len(data) > 30_000 or not re.fullmatch(r"data:image/(png|webp|jpeg);base64,[A-Za-z0-9+/=]+", data):
        raise ApiError(422, "invalid", "Use a small PNG, WEBP or JPEG image")
    else:
        tx.all("INSERT INTO platform_logos(key,data) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET data=excluded.data", key, data)
    _log(tx, req, aid, "platform.logo", key)
    return logo_list(tx, req, aid)


def G(path, perm, fn):
    return route(B + path, "GET", guarded(perm, fn))


def P(path, perm, fn):
    return route(B + path, "POST", guarded(perm, fn))


def N(path, perm, fn):
    return route(B + path, "POST", networked(perm, fn))


ROUTES = [
    route(B + "/login", "POST", login), route(B + "/refresh", "POST", refresh),
    P("/logout", None, logout), G("/me", None, me), P("/password", None, own_password),
    P("/2fa/setup", None, twofa_setup), P("/2fa/enable", None, twofa_enable), P("/2fa/disable", None, twofa_disable),
    G("/dashboard", "dashboard.view", dashboard),
    G("/customers", "customers.view", customers), G("/customers/{id}", "customers.view", customer),
    P("/customers/{id}", "customers.manage", customer_update), P("/customers/{id}/adjust", "wallet.manage", adjust),
    G("/orders", "orders.view", order_list), G("/orders/{id}", "orders.view", order_get), N("/orders/{id}/{action}", "orders.manage", order_action),
    G("/services", "services.manage", service_list), P("/services/bulk", "services.manage", service_bulk), P("/services/{id}", "services.manage", service_update),
    G("/categories", "services.manage", category_list), P("/categories", "services.manage", category_save),
    G("/deposits", "deposits.view", deposit_list), G("/deposits/{id}/records", "deposits.view", deposit_records),
    N("/deposits/{id}/reverify", "deposits.view", deposit_reverify), P("/deposits/{id}/manual-credit", "wallet.manage", deposit_manual),
    G("/promos", "promos.manage", promo_list), P("/promos", "promos.manage", promo_save), G("/promos/{id}/history", "promos.manage", promo_history),
    G("/referrals", "referrals.manage", referral_list), P("/referrals/{id}", "referrals.manage", referral_block),
    G("/loyalty", "loyalty.manage", loyalty_history), P("/loyalty/campaign", "loyalty.manage", loyalty_campaign),
    G("/tickets", "support.manage", ticket_list), G("/tickets/{id}", "support.manage", ticket_get), P("/tickets/{id}", "support.manage", ticket_update),
    G("/notifications", "notifications.manage", notification_list), P("/notifications", "notifications.manage", notification_send),
    G("/settings", "settings.manage", settings_get), P("/settings", "settings.manage", settings_save), P("/maintenance", "settings.manage", maintenance),
    G("/integration", "integration.manage", integration_status), N("/integration/check", "integration.manage", integration_check), N("/integration/sync", "integration.manage", integration_sync),
    G("/payment", "settings.manage", payment_get), P("/payment", "settings.manage", payment_save),
    P("/payment/reset", "settings.manage", payment_reset), N("/payment/test", "settings.manage", payment_test),
    G("/admins", "admins.manage", admin_list), P("/admins", "admins.manage", admin_save),
    G("/logs", "logs.view", logs),
    G("/force-join", "settings.manage", join_list), N("/force-join", "settings.manage", join_add), N("/force-join/{id}", "settings.manage", join_change),
    G("/logos", "services.manage", logo_list), P("/logos", "services.manage", logo_save),
]
