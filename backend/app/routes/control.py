"""Admin: pricing management, reports, API logs and system health."""
import csv
import io
from decimal import Decimal

from ..core import ApiError, dec, integer, now, put_setting, setting, text
from ..services import deposits, mailer, pricing, telegram
from .admin import G, P, _id, _log, _page, _search

MANAGE = "pricing.manage"
MAX = Decimal(100000)
TINY = Decimal("0.000001")


def _percent(value, field="markup_percent", optional=False):
    if optional and value in (None, ""):
        return None
    return dec(value, field, Decimal(0), Decimal(10000))


def _service(tx, sid):
    s = tx.one("SELECT * FROM services WHERE id=%s FOR UPDATE", integer(sid, "service_id", 1))
    if not s:
        raise ApiError(404, "not_found", "Service not found")
    return s


def overview(tx, req, aid):
    where, params = _search(req, "s.display_name", "c.name", "s.id")
    if req.query.get("below_cost") == "true":
        where += " AND s.selling_price < s.cost_per_1000"
    rows = tx.all("SELECT s.*, c.name AS category FROM services s JOIN categories c ON c.id=s.category_id "
                  f"WHERE {where} ORDER BY c.sort, s.id {_page(req)}", *params)
    items = []
    for s in rows:
        price, rule = pricing.default_price(tx, s), pricing.formula(tx, s)
        cost = s["cost_per_1000"]
        mode = "manual" if s["price_override"] is not None else "markup"
        items.append({"id": s["id"], "name": s["display_name"], "category": s["category"], "cost": cost, "price": price,
                      "mode": mode, "markup_percent": s["markup_percent"], "markup_fixed": s["markup_fixed"],
                      "profit": price - cost, "margin": ((price - cost) / price * 100).quantize(Decimal("0.1")) if price else None,
                      "rule_price": rule, "outdated": rule != price, "below_cost": price < cost})
    return {"items": items, "default_markup_percent": setting(tx, "default_markup_percent"),
            "categories": tx.all("SELECT id, name, markup_percent FROM categories ORDER BY sort, name"),
            "below_cost": tx.val("SELECT count(*) FROM services WHERE enabled AND selling_price < cost_per_1000")}


def default_markup(tx, req, aid):
    value = _percent(req.body.get("markup_percent"))
    put_setting(tx, "default_markup_percent", f"{value:f}")
    _log(tx, req, aid, "pricing.default", detail=str(value))
    return {"ok": True}


def category_markup(tx, req, aid):
    value = _percent(req.body.get("markup_percent"), optional=True)
    tx.all("UPDATE categories SET markup_percent=%s WHERE id=%s", value, _id(req))
    _log(tx, req, aid, "pricing.category", _id(req), str(value))
    return {"ok": True}


def recalculate(tx, req, aid):
    """Preview (default) or apply the markup rules to stored prices. Manual prices are left alone."""
    category = req.body.get("category_id")
    where, params = "price_override IS NULL", []
    if category not in (None, ""):
        where += " AND category_id=%s"
        params.append(integer(category, "category_id", 1))
    apply = req.body.get("apply") is True
    changes = []
    for s in tx.all(f"SELECT * FROM services WHERE {where} ORDER BY id", *params):
        new = pricing.formula(tx, s)
        if new != s["selling_price"]:
            changes.append({"id": s["id"], "name": s["display_name"], "cost": s["cost_per_1000"], "old": s["selling_price"], "new": new})
            if apply:
                pricing.store(tx, s["id"], aid)
    if apply:
        _log(tx, req, aid, "pricing.recalculate", len(changes))
    return {"applied": apply, "count": len(changes), "changes": changes[:200]}


def _set_service(tx, aid, s, body):
    old = pricing.default_price(tx, s)
    mode = body.get("mode")
    if mode == "manual":
        price = dec(body.get("price"), "price", TINY, MAX)
        tx.all("UPDATE services SET price_override=%s, selling_price=%s, updated_at=now() WHERE id=%s", price, price, s["id"])
    elif mode == "markup":
        tx.all("UPDATE services SET price_override=NULL, markup_percent=%s, markup_fixed=%s, updated_at=now() WHERE id=%s",
               _percent(body.get("markup_percent"), optional=True),
               None if body.get("markup_fixed") in (None, "") else dec(body["markup_fixed"], "markup_fixed", Decimal(0), MAX), s["id"])
        pricing.store(tx, s["id"], None)
    else:
        raise ApiError(422, "invalid", "mode must be manual or markup")
    new = pricing.default_price(tx, _service(tx, s["id"]))
    pricing.record(tx, "default", None, s["id"], old, new, aid)
    return new


def service_price(tx, req, aid):
    s = _service(tx, req.path["id"])
    price = _set_service(tx, aid, s, req.body)
    _log(tx, req, aid, "pricing.service", s["id"], str(price))
    return {"price": price}


def bulk(tx, req, aid):
    ids = req.body.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500:
        raise ApiError(422, "invalid", "Select 1-500 services")
    change = req.body.get("change")
    for sid in ids:
        s = _service(tx, sid)
        if change == "markup":
            _set_service(tx, aid, s, {"mode": "markup", "markup_percent": req.body.get("value")})
        elif change == "adjust":
            factor = 1 + dec(req.body.get("value"), "value", Decimal(-90), Decimal(1000)) / 100
            new = (pricing.default_price(tx, s) * factor).quantize(TINY)
            _set_service(tx, aid, s, {"mode": "manual", "price": f"{new:f}"})
        else:
            raise ApiError(422, "invalid", "change must be markup or adjust")
    _log(tx, req, aid, "pricing.bulk", len(ids), f"{change} {req.body.get('value')}")
    return {"updated": len(ids)}


def history(tx, req, aid):
    return {"items": tx.all("SELECT h.created_at, h.scope, h.subject_id, h.service_id, s.display_name, h.old_price, h.new_price, a.email AS admin "
                            "FROM price_history h LEFT JOIN services s ON s.id=h.service_id LEFT JOIN admins a ON a.id=h.admin_id "
                            f"ORDER BY h.id DESC {_page(req)}")}


def groups(tx, req, aid):
    return {"items": tx.all("SELECT g.id, g.name, g.discount_percent, (SELECT count(*) FROM users u WHERE u.pricing_group_id=g.id) AS users, "
                            "(SELECT count(*) FROM resellers r WHERE r.pricing_group_id=g.id) AS resellers FROM pricing_groups g ORDER BY g.name")}


def group_save(tx, req, aid):
    name = text(req.body, "name", 2, 60)
    discount = dec(req.body.get("discount_percent") or 0, "discount_percent", Decimal(0), Decimal(90))
    if tx.one("SELECT 1 AS x FROM pricing_groups WHERE name=%s AND id<>%s", name, integer(req.body.get("id") or 0, "id")):
        raise ApiError(409, "exists", "A group with this name already exists")
    if req.body.get("id"):
        tx.all("UPDATE pricing_groups SET name=%s, discount_percent=%s WHERE id=%s", name, discount, integer(req.body["id"], "id", 1))
    else:
        tx.all("INSERT INTO pricing_groups(name,discount_percent) VALUES (%s,%s)", name, discount)
    _log(tx, req, aid, "pricing.group", name, str(discount))
    return groups(tx, req, aid)


def group_get(tx, req, aid):
    return {"prices": tx.all("SELECT p.service_id, s.display_name, p.price FROM group_prices p JOIN services s ON s.id=p.service_id "
                             "WHERE p.group_id=%s ORDER BY p.service_id", _id(req))}


def _override(tx, req, aid, table, column, owner, scope):
    s = _service(tx, req.body.get("service_id"))
    old = tx.val(f"SELECT price FROM {table} WHERE {column}=%s AND service_id=%s", owner, s["id"])
    value = req.body.get("price")
    new = None if value in (None, "") else dec(value, "price", TINY, MAX)
    if new is None:
        tx.all(f"DELETE FROM {table} WHERE {column}=%s AND service_id=%s", owner, s["id"])
    else:
        tx.all(f"INSERT INTO {table}({column},service_id,price) VALUES (%s,%s,%s) "
               f"ON CONFLICT ({column},service_id) DO UPDATE SET price=excluded.price", owner, s["id"], new)
    pricing.record(tx, scope, owner, s["id"], old, new, aid)
    _log(tx, req, aid, f"pricing.{scope}", owner, f"service {s['id']}: {new}")


def group_price(tx, req, aid):
    if not tx.one("SELECT 1 AS x FROM pricing_groups WHERE id=%s", _id(req)):
        raise ApiError(404, "not_found", "Group not found")
    _override(tx, req, aid, "group_prices", "group_id", _id(req), "group")
    return group_get(tx, req, aid)


def _assign(tx, req, table):
    gid = req.body.get("group_id")
    gid = None if gid in (None, "", 0, "0") else integer(gid, "group_id", 1)
    if gid and not tx.one("SELECT 1 AS x FROM pricing_groups WHERE id=%s", gid):
        raise ApiError(422, "invalid", "Unknown group")
    tx.all(f"UPDATE {table} SET pricing_group_id=%s WHERE id=%s", gid, _id(req))
    return gid


def user_get(tx, req, aid):
    u = tx.one("SELECT id, email, pricing_group_id FROM users WHERE id=%s", _id(req))
    if not u:
        raise ApiError(404, "not_found", "Customer not found")
    u["prices"] = tx.all("SELECT p.service_id, s.display_name, p.price FROM user_prices p JOIN services s ON s.id=p.service_id "
                         "WHERE p.user_id=%s ORDER BY p.service_id", u["id"])
    u["groups"] = tx.all("SELECT id, name FROM pricing_groups ORDER BY name")
    return u


def user_save(tx, req, aid):
    user_get(tx, req, aid)
    if "group_id" in req.body:
        _log(tx, req, aid, "pricing.assign_user", _id(req), str(_assign(tx, req, "users")))
    if req.body.get("service_id"):
        _override(tx, req, aid, "user_prices", "user_id", _id(req), "user")
    return user_get(tx, req, aid)


def reseller_group(tx, req, aid):
    _log(tx, req, aid, "pricing.assign_reseller", _id(req), str(_assign(tx, req, "resellers")))
    return {"ok": True}


def preview(tx, req, aid):
    s = _service(tx, req.query.get("service_id"))
    uid, rid = req.query.get("user_id"), req.query.get("reseller_id")
    reseller = None
    if rid:
        reseller = tx.one("SELECT * FROM resellers WHERE id=%s", integer(rid, "reseller_id", 1))
        if not reseller:
            raise ApiError(404, "not_found", "Reseller not found")
    price = pricing.Book(tx, integer(uid or 0, "user_id"), reseller).price(s)
    return {"service": s["display_name"], "cost": s["cost_per_1000"], "default_price": pricing.default_price(tx, s),
            "price": price, "profit": price - s["cost_per_1000"]}


# ---------- reports ----------
EXPORTS = {
    "orders": ("orders.view", "SELECT o.id, o.created_at, u.email, r.email AS reseller, o.service_name, o.quantity, o.charge, o.refunded, o.status "
               "FROM orders o LEFT JOIN users u ON u.id=o.user_id LEFT JOIN resellers r ON r.id=o.reseller_id ORDER BY o.id DESC LIMIT 10000"),
    "deposits": ("deposits.view", "SELECT d.id, d.created_at, u.email, r.email AS reseller, d.pay_amount, d.credited_amount, d.status, d.tx_hash "
                 "FROM deposits d LEFT JOIN users u ON u.id=d.user_id LEFT JOIN resellers r ON r.id=d.reseller_id ORDER BY d.id DESC LIMIT 10000"),
    "customers": ("customers.view", "SELECT u.id, u.created_at, u.email, u.name, u.status, w.balance FROM users u "
                  "JOIN wallets w ON w.user_id=u.id ORDER BY u.id DESC LIMIT 10000"),
}


def _cell(value):
    """Stops spreadsheet programs from running customer text as a formula."""
    s = "" if value is None else f"{value:f}" if isinstance(value, Decimal) else str(value)
    return "'" + s if s.startswith(("=", "+", "-", "@", "\t", "\r")) and not isinstance(value, Decimal) else s


def export(kind):
    def handler(tx, req, aid):
        rows = tx.all(EXPORTS[kind][1])
        out = io.StringIO()
        writer = csv.writer(out)
        if rows:
            writer.writerow(rows[0].keys())
            writer.writerows([[_cell(v) for v in row.values()] for row in rows])
        _log(tx, req, aid, "report.export", kind, str(len(rows)))
        return {"filename": f"aurevan-{kind}-{now():%Y%m%d}.csv", "csv": out.getvalue(), "rows": len(rows)}
    return handler


def api_logs(tx, req, aid):
    where, params = _search(req, "r.email", "q.action", "q.code")
    if req.query.get("errors") == "true":
        where += " AND NOT q.ok"
    return {"items": tx.all("SELECT q.created_at, r.email, q.action, q.ok, q.code, q.ip FROM reseller_requests q "
                            f"JOIN resellers r ON r.id=q.reseller_id WHERE {where} ORDER BY q.id DESC {_page(req)}", *params)}


def system_health(tx, req, aid):
    p = deposits.payment_config(tx, req.cfg)
    last = tx.one("SELECT action, ok, code, created_at FROM integration_events ORDER BY id DESC LIMIT 1")
    return {"checks": [
        {"name": "Database", "ok": True, "detail": f"{tx.val('SELECT pg_database_size(current_database())') // 1048576} MB"},
        {"name": "Migrations", "ok": True, "detail": str(tx.val("SELECT max(name) FROM schema_migrations"))},
        {"name": "Provider configured", "ok": bool(req.cfg.provider_url and req.cfg.provider_key), "detail": ""},
        {"name": "Last provider call", "ok": bool(last and last["ok"]), "detail": f"{last['action']} {last['code'] or ''}" if last else "none yet"},
        {"name": "Deposits configured", "ok": deposits.ready(p), "detail": " ".join(deposits.problems(p))},
        {"name": "Deposits waiting over 1 hour", "ok": not (n := tx.val("SELECT count(*) FROM deposits WHERE status='Verifying' AND submitted_at < now()-interval '1 hour'")), "detail": str(n)},
        {"name": "Orders needing review", "ok": not (m := tx.val("SELECT count(*) FROM orders WHERE sync_problem IS NOT NULL")), "detail": str(m)},
        {"name": "Email", "ok": mailer.configured(req.cfg), "detail": "optional"},
        {"name": "Telegram", "ok": telegram.configured(req.cfg), "detail": "optional"},
    ]}


ROUTES = [
    G("/pricing", MANAGE, overview), P("/pricing/default", MANAGE, default_markup),
    P("/pricing/categories/{id}", MANAGE, category_markup), P("/pricing/recalculate", MANAGE, recalculate),
    P("/pricing/services/{id}", MANAGE, service_price), P("/pricing/bulk", MANAGE, bulk),
    G("/pricing/history", MANAGE, history), G("/pricing/preview", MANAGE, preview),
    G("/pricing/groups", MANAGE, groups), P("/pricing/groups", MANAGE, group_save),
    G("/pricing/groups/{id}", MANAGE, group_get), P("/pricing/groups/{id}/prices", MANAGE, group_price),
    G("/pricing/users/{id}", MANAGE, user_get), P("/pricing/users/{id}", MANAGE, user_save),
    P("/pricing/resellers/{id}", MANAGE, reseller_group),
    *[G(f"/export/{kind}", perm, export(kind)) for kind, (perm, _) in EXPORTS.items()],
    G("/api-logs", "resellers.manage", api_logs), G("/system-health", "logs.view", system_health),
]
