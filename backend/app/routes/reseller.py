"""Reseller API (SMM Panel API v2 style) at POST /api/v2, plus the public application form.

v2 convention: HTTP 200 with {"error": "...", "code": "..."} for failures.
"""
import hashlib
import ipaddress
import logging
import uuid

from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse
from starlette.routing import Route

from ..core import ApiError, email_of, rate_limit, setting, text
from ..database import db
from ..services import catalog, deposits, orders
from .common import MAX_BODY, read_form, reply

log = logging.getLogger("aurevan.reseller")


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def client_ip(request):
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[-1].strip() or (request.client.host if request.client else "?")


def ip_allowed(rules, ip):
    if not rules.strip():
        return True
    try:
        address = ipaddress.ip_address(ip)
        return any(address in ipaddress.ip_network(r.strip(), strict=False) for r in rules.split(",") if r.strip())
    except ValueError:
        return False


def authenticate(key, ip):
    rate_limit(f"v2-ip:{ip}", 600, 60)
    with db.transaction() as tx:
        r = tx.one("SELECT r.*, k.id AS key_id FROM reseller_keys k JOIN resellers r ON r.id=k.reseller_id "
                   "WHERE k.key_hash=%s AND k.revoked_at IS NULL", key_hash(str(key or "")))
        if not r:
            raise ApiError(401, "invalid_key", "Invalid API key")
        if r["user_id"] and tx.val("SELECT status FROM users WHERE id=%s", r["user_id"]) != "active":
            raise ApiError(403, "suspended", "This reseller account is not active")
        if r["status"] != "active":
            raise ApiError(403, "suspended", "This reseller account is not active")
        if not ip_allowed(r["allowed_ips"], ip):
            raise ApiError(403, "ip_not_allowed", "Requests from this IP address are not allowed")
        tx.all("UPDATE reseller_keys SET last_used_at=now() WHERE id=%s", r["key_id"])
    rate_limit(f"v2:{r['id']}", r["rate_per_minute"], 60)
    return r


def _number(value, field="order"):
    value = str(value or "").strip().lstrip("#")
    if not value.isdigit() or len(value) > 15:
        raise ApiError(422, "invalid", f"Incorrect {field} ID")
    return int(value)


def _ids(value, field="order"):
    ids = [v.strip() for v in str(value or "").split(",") if v.strip()]
    if not 1 <= len(ids) <= 100:
        raise ApiError(422, "invalid", f"Give 1 to 100 {field} IDs")
    return ids


def _maintenance():
    with db.transaction() as tx:
        if setting(tx, "maintenance"):
            raise ApiError(503, "maintenance", setting(tx, "maintenance_message"))


def services(cfg, r, f):
    with db.transaction() as tx:
        rows = tx.all("SELECT s.*, c.name AS category FROM services s JOIN categories c ON c.id=s.category_id "
                      "WHERE s.enabled AND s.available AND c.active ORDER BY c.sort, s.sort, s.id")
        out = []
        for s in rows:
            if s["service_type"] not in catalog.ORDER_FIELDS:
                continue
            low, high = catalog.limits(s)
            out.append({"service": s["id"], "name": s["display_name"], "type": "Default", "category": s["category"],
                        "rate": f"{orders.reseller_price(tx, r, s):f}", "min": str(low), "max": str(high),
                        "refill": s["refill"], "cancel": s["cancel"], "dripfeed": s["drip_feed"]})
        return out


def add(cfg, r, f):
    _maintenance()
    body = {"service_id": f.get("service"), "link": f.get("link"), "quantity": f.get("quantity"),
            "runs": f.get("runs"), "interval": f.get("interval")}
    # Optional request_id makes a retry safe: the same value never creates or charges a second order.
    key = str(f.get("request_id") or "") or uuid.uuid4().hex
    return {"order": orders.place(cfg, None, body, key, reseller=r)["id"]}


def _status_of(tx, r, oid):
    o = tx.one("SELECT charge, refunded, status, start_count, remains FROM orders WHERE id=%s AND reseller_id=%s", oid, r["id"])
    if not o:
        return {"error": "Incorrect order ID"}
    return {"charge": f"{o['charge'] - o['refunded']:f}", "start_count": "" if o["start_count"] is None else str(o["start_count"]),
            "status": "In progress" if o["status"] == "In Progress" else o["status"],
            "remains": "" if o["remains"] is None else str(o["remains"]), "currency": "USD"}


def status(cfg, r, f):
    if f.get("orders"):
        return multi_status(cfg, r, f)
    with db.transaction() as tx:
        result = _status_of(tx, r, _number(f.get("order")))
    if "error" in result:
        raise ApiError(404, "not_found", result["error"])
    return result


def multi_status(cfg, r, f):
    with db.transaction() as tx:
        return {i: _status_of(tx, r, int(i)) if i.isdigit() and len(i) <= 15 else {"error": "Incorrect order ID"}
                for i in _ids(f.get("orders"))}


def _refill_one(cfg, r, oid):
    result = orders.request_refill(cfg, None, oid, reseller_id=r["id"])
    if result["status"] in ("Rejected", "Failed"):
        raise ApiError(409, "not_eligible", "Refill was not accepted")
    return result["id"]


def _each(values, field, fn):
    out = []
    for v in values:
        try:
            out.append({field: int(v), **fn(_number(v, field))})
        except ApiError as e:
            out.append({field: v, "error": e.message})
    return out


def refill(cfg, r, f):
    _maintenance()
    if f.get("orders"):
        return multi_refill(cfg, r, f)
    return {"refill": _refill_one(cfg, r, _number(f.get("order")))}


def multi_refill(cfg, r, f):
    _maintenance()
    result = []
    for item in _each(_ids(f.get("orders")), "order", lambda oid: {"refill": _refill_one(cfg, r, oid)}):
        if "error" in item:
            item = {"order": item["order"], "refill": {"error": item["error"]}}
        result.append(item)
    return result


def _refill_state(r, rid):
    with db.transaction() as tx:
        row = tx.one("SELECT f.status FROM refill_requests f JOIN orders o ON o.id=f.order_id WHERE f.id=%s AND o.reseller_id=%s", rid, r["id"])
    if not row:
        raise ApiError(404, "not_found", "Refill not found")
    return {"status": "Pending" if row["status"] in ("Requested", "Processing", "Unknown") else row["status"]}


def refill_status(cfg, r, f):
    if f.get("refills"):
        return multi_refill_status(cfg, r, f)
    return _refill_state(r, _number(f.get("refill"), "refill"))


def multi_refill_status(cfg, r, f):
    return _each(_ids(f.get("refills"), "refill"), "refill", lambda rid: _refill_state(r, rid))


def cancel(cfg, r, f):
    _maintenance()

    def one(oid):
        if orders.request_cancel(cfg, None, oid, reseller_id=r["id"])["status"] == "Rejected":
            return {"cancel": {"error": "Cancellation was not accepted"}}
        return {"cancel": 1}

    return [{"order": i["order"], "cancel": {"error": i["error"]}} if "error" in i else i
            for i in _each(_ids(f.get("orders") or f.get("order")), "order", one)]


def balance(cfg, r, f):
    with db.transaction() as tx:
        value = tx.val("SELECT balance FROM reseller_wallets WHERE reseller_id=%s", r["id"])
    return {"balance": f"{value:f}", "currency": "USD"}


def _deposit_view(d):
    return {"deposit": d["id"], "status": d["status"], "pay_amount": d["pay_amount"], "address": d["receiving_address"],
            "asset": d["asset"], "network": d["network"], "tx_hash": d["tx_hash"], "credited_amount": d["credited_amount"],
            "confirmations": d["confirmations"], "reason": d["reason"], "expires_at": d["expires_at"]}


def deposit(cfg, r, f):
    _maintenance()
    return _deposit_view(deposits.create(cfg, None, f.get("amount"), reseller_id=r["id"]))


def deposit_submit(cfg, r, f):
    return _deposit_view(deposits.submit(cfg, None, _number(f.get("deposit"), "deposit"), f.get("tx_hash"), reseller_id=r["id"]))


def deposit_status(cfg, r, f):
    with db.transaction() as tx:
        return _deposit_view(deposits.view(tx, _number(f.get("deposit"), "deposit"), None, r["id"]))


def transactions(cfg, r, f):
    page = max(1, min(_number(f.get("page") or 1, "page"), 100000))
    with db.transaction() as tx:
        return tx.all("SELECT id, type, amount, balance_after, description, created_at FROM reseller_transactions "
                      "WHERE reseller_id=%s ORDER BY id DESC LIMIT 100 OFFSET %s", r["id"], (page - 1) * 100)


ACTIONS = {fn.__name__: fn for fn in (services, add, status, multi_status, refill, multi_refill, refill_status,
                                      multi_refill_status, cancel, balance, deposit, deposit_submit, deposit_status, transactions)}


def _usage(rid, action, failed):
    with db.transaction() as tx:
        tx.all("INSERT INTO reseller_usage AS u(reseller_id,day,action,calls,errors) VALUES (%s,CURRENT_DATE,%s,1,%s) "
               "ON CONFLICT (reseller_id,day,action) DO UPDATE SET calls=u.calls+1, errors=u.errors+excluded.errors",
               rid, action, int(failed))


def _record(rid, action, code, ip):
    with db.transaction() as tx:
        tx.all("INSERT INTO reseller_requests(reseller_id,action,ok,code,ip) VALUES (%s,%s,%s,%s,%s)", rid, action, code is None, code, ip)


def handle(cfg, form, ip):
    reseller, action, failed, code = None, str(form.get("action") or ""), True, None
    try:
        reseller = authenticate(form.get("key"), ip)
        if action not in ACTIONS:
            raise ApiError(422, "unknown_action", "Unknown action")
        result = ACTIONS[action](cfg, reseller, form)
        failed = False
        return result
    except ApiError as e:
        code = e.code
        return {"error": e.message, "code": e.code}
    except Exception:
        code = "server_error"
        log.exception("reseller api error action=%r", action[:30])
        return {"error": "Something went wrong. Check order status before retrying.", "code": "server_error"}
    finally:
        if reseller:
            name = action if action in ACTIONS else "unknown"
            _usage(reseller["id"], name, failed)
            _record(reseller["id"], name, code, ip)


async def v2(request):
    try:
        form = await read_form(request, MAX_BODY)
    except ApiError as e:
        return reply({"error": e.message, "code": e.code})
    return reply(await run_in_threadpool(handle, request.app.state.cfg, form, client_ip(request)))


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>AUREVAN SMM API Reseller</title><link rel=icon href=/favicon.png><link rel=stylesheet href=/admin/admin.css><html data-theme=dark>
<div class=login><form class=card method=post action=/reseller><img class=login-logo src=/aurevan-logo.png alt="AUREVAN SMM" width=190><h1>API Reseller application</h1>%s</form></div>"""
FIELDS = """<label>Business name<input name=name required maxlength=80></label><label>Email<input name=email type=email required></label>
<label>Website or app<input name=website maxlength=200></label><label>How will you use the API?<textarea name=description maxlength=1000></textarea></label>
<button class=primary>Apply</button>"""


def apply(cfg, form, ip):
    rate_limit(f"apply:{ip}", 5, 3600)
    email = email_of(form)
    with db.transaction() as tx:
        row = tx.one("INSERT INTO resellers(name,email,website,description) VALUES (%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING RETURNING id",
                     text(form, "name", 2, 80), email, text(form, "website", 0, 200), text(form, "description", 0, 1000))
        if row:
            tx.all("INSERT INTO reseller_wallets(reseller_id) VALUES (%s)", row["id"])


async def apply_page(request):
    if request.method == "GET":
        return HTMLResponse(PAGE % FIELDS)
    try:
        form = await read_form(request, MAX_BODY)
        await run_in_threadpool(apply, request.app.state.cfg, form, client_ip(request))
    except ApiError as e:
        return HTMLResponse(PAGE % f"<p class=error>{e.message}</p>{FIELDS}", status_code=e.status)
    return HTMLResponse(PAGE % "<p>Application received. We will contact you by email.</p>")


ROUTES = [Route("/api/v2", v2, methods=["POST"]), Route("/reseller", apply_page, methods=["GET", "POST"])]
