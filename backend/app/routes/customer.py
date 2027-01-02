"""Customer API. Responses are built from explicit columns so internal fields cannot leak."""
import uuid

from reportlab.graphics.barcode import qrencoder

from ..core import (ApiError, authenticate, check_password, hash_password, integer, password_of, rate_limit, setting, text)
from ..database import db
from ..services import catalog, deposits, gate, orders, pricing, rewards, telegram
from .common import route

B = "/api/v1"
# Customers who switch optional messages off no longer receive promotions. Takes the user id.
WANTED = "(n.kind <> 'promotion' OR (SELECT notifications_enabled FROM users WHERE id=%s))"


def _auth(tx, req, restricted=False):
    """`restricted` operations are refused during maintenance."""
    uid, sid = authenticate(tx, req.cfg, "user", req.headers.get("authorization"))
    if tx.val("SELECT status FROM users WHERE id=%s", uid) != "active":
        raise ApiError(403, "suspended", "This account is suspended. Contact support.")
    if restricted and setting(tx, "maintenance"):
        raise ApiError(503, "maintenance", setting(tx, "maintenance_message"))
    return uid, sid


def authed(fn, restricted=False):
    def handler(req):
        with db.transaction() as tx:
            uid, sid = _auth(tx, req, restricted)
        # Asking Telegram is a network call, so it happens outside any transaction.
        gate.require(req.cfg, uid)
        with db.transaction() as tx:
            req.sid = sid
            return fn(tx, req, uid)
    return handler


def deposit_qr(tx, req, uid):
    """QR modules of the receiving address, for the web app to draw."""
    address = deposits.view(tx, _id(req), uid)["receiving_address"]
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(address)
    code.make()
    n = code.getModuleCount()
    return {"rows": ["".join("1" if code.isDark(r, c) else "0" for c in range(n)) for r in range(n)]}


def _like(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _id(req):
    return integer(req.path["id"], "id", 1)


def config(req):
    with db.transaction() as tx:
        p = deposits.payment_config(tx, req.cfg)
        return {"maintenance": setting(tx, "maintenance"), "maintenance_message": setting(tx, "maintenance_message"),
                "deposits_available": deposits.ready(p), "min_deposit": setting(tx, "min_deposit"),
                "max_deposit": setting(tx, "max_deposit"), "privacy_policy": setting(tx, "privacy_policy"),
                "terms": setting(tx, "terms"), "about": setting(tx, "about"),
                "support_categories": setting(tx, "support_categories"),
                "telegram_enabled": telegram.configured(req.cfg)}


def _services(tx, uid, where="", params=(), tail="ORDER BY c.sort, s.sort, s.id LIMIT 100"):
    markup = setting(tx, "default_markup_percent")
    rows = tx.all("SELECT s.*, c.name AS category FROM services s JOIN categories c ON c.id=s.category_id "
                  f"WHERE s.enabled AND s.available AND c.active {where} {tail}", *params)
    book = pricing.Book(tx, uid)
    liked = {r["service_id"] for r in tx.all("SELECT service_id FROM favorites WHERE user_id=%s", uid)}
    return [{**catalog.public_view(s, markup, book.price(s)), "favorite": s["id"] in liked} for s in rows]


def dashboard(tx, req, uid):
    counts = {r["status"]: r["n"] for r in tx.all("SELECT status, count(*) AS n FROM orders WHERE user_id=%s GROUP BY status", uid)}
    return {
        "balance": tx.val("SELECT balance FROM wallets WHERE user_id=%s", uid),
        "total_orders": sum(counts.values()), "completed": counts.get("Completed", 0),
        "pending": counts.get("Pending", 0),
        "processing": counts.get("Processing", 0) + counts.get("In Progress", 0),
        "total_deposits": tx.val("SELECT COALESCE(SUM(amount),0) FROM wallet_transactions WHERE user_id=%s AND type='deposit'", uid),
        "total_spending": tx.val("SELECT COALESCE(-SUM(amount),0) FROM wallet_transactions WHERE user_id=%s AND type IN ('order_payment','refund')", uid),
        "today_orders": tx.val("SELECT count(*) FROM orders WHERE user_id=%s AND created_at >= date_trunc('day', now())", uid),
        "daily_spending": tx.all("SELECT to_char(d.day,'MM-DD') AS day, COALESCE(-SUM(t.amount),0) AS amount "
                                 "FROM generate_series(CURRENT_DATE - 13, CURRENT_DATE, interval '1 day') AS d(day) "
                                 "LEFT JOIN wallet_transactions t ON t.user_id=%s AND t.type IN ('order_payment','refund') "
                                 "AND t.created_at >= d.day AND t.created_at < d.day + interval '1 day' GROUP BY d.day ORDER BY d.day", uid),
        "recent_transactions": tx.all("SELECT type, amount, description, created_at FROM wallet_transactions WHERE user_id=%s ORDER BY id DESC LIMIT 5", uid),
        "recent_orders": tx.all(f"SELECT {orders.CUSTOMER_COLUMNS} FROM orders WHERE user_id=%s ORDER BY id DESC LIMIT 5", uid),
        "popular_services": _services(tx, uid, tail="ORDER BY s.featured DESC, (SELECT count(*) FROM orders o WHERE o.service_id=s.id) DESC, s.id LIMIT 6"),
        "announcements": tx.all("SELECT n.kind, n.title, n.body, n.created_at FROM notifications n WHERE n.user_id IS NULL "
                                f"AND n.kind IN ('announcement','promotion','maintenance') AND {WANTED} ORDER BY n.id DESC LIMIT 5", uid),
        "unread_notifications": tx.val(
            "SELECT count(*) FROM notifications n WHERE (n.user_id=%s OR (n.user_id IS NULL AND n.created_at >= (SELECT created_at FROM users WHERE id=%s))) "
            f"AND {WANTED} AND NOT EXISTS (SELECT 1 FROM notification_reads r WHERE r.notification_id=n.id AND r.user_id=%s)", uid, uid, uid, uid),
    }


def categories(tx, req, uid):
    return {"items": tx.all("SELECT id, name FROM categories c WHERE active AND EXISTS "
                            "(SELECT 1 FROM services s WHERE s.category_id=c.id AND s.enabled AND s.available) ORDER BY sort, name")}


def platforms(tx, req, uid):
    """The buttons on the New order screen: one per platform that has something to order."""
    counts = {r["key"]: r["n"] for r in tx.all(
        f"SELECT {catalog.PLATFORM_SQL} AS key, count(*) AS n FROM services s JOIN categories c ON c.id=s.category_id "
        "WHERE s.enabled AND s.available AND c.active GROUP BY 1")}
    logos = {r["key"]: r["data"] for r in tx.all("SELECT key, data FROM platform_logos")}
    return {"items": [{"key": k, "name": n, "count": counts[k], "logo": logos.get(k)} for k, n, _ in catalog.PLATFORMS if k in counts]}


def services(tx, req, uid):
    limit, offset = req.page()
    where, params = "", []
    if req.query.get("category_id"):
        where += " AND s.category_id=%s"
        params.append(integer(req.query["category_id"], "category_id", 1))
    if req.query.get("platform"):
        where += f" AND {catalog.PLATFORM_SQL}=%s"
        params.append(req.query["platform"][:20])
    if req.query.get("q"):
        where += " AND (s.display_name ILIKE %s OR s.description ILIKE %s)"
        params += [_like(req.query["q"][:80])] * 2
    if req.query.get("favorites") == "true":
        where += " AND s.id IN (SELECT service_id FROM favorites WHERE user_id=%s)"
        params.append(uid)
    for flag in ("refill", "cancel"):
        if req.query.get(flag) == "true":
            where += f" AND s.{flag}"
    return {"items": _services(tx, uid, where, params, f"ORDER BY c.sort, s.sort, s.id LIMIT {limit} OFFSET {offset}")}


def service(tx, req, uid):
    items = _services(tx, uid, "AND s.id=%s", [_id(req)])
    if not items:
        raise ApiError(404, "not_found", "This service is not available")
    return items[0]


def order_quote(tx, req, uid):
    q = orders.quote(tx, uid, req.body)
    balance = tx.val("SELECT balance FROM wallets WHERE user_id=%s", uid)
    s = q["service"]
    minutes = tx.val("SELECT avg(EXTRACT(EPOCH FROM (h.created_at - o.created_at)))/60 FROM "
                     "(SELECT id, created_at FROM orders WHERE service_id=%s AND status='Completed' ORDER BY id DESC LIMIT 20) o "
                     "JOIN order_status_history h ON h.order_id=o.id AND h.status='Completed'", s["id"])
    return {"delivery_info": s["delivery_info"], "description": s["description"], "rules": setting(tx, "order_rules"),
            "recent_minutes": None if minutes is None else max(1, int(minutes)),
            "subtotal": q["subtotal"], "discount": q["discount"], "total": q["total"],
            "balance": balance, "sufficient": balance >= q["total"]}


def order_create(req):
    with db.transaction() as tx:
        uid, _ = _auth(tx, req, restricted=True)
    gate.require(req.cfg, uid)
    rate_limit(f"order:{uid}", 30, 60)
    return orders.place(req.cfg, uid, req.body, req.headers.get("idempotency-key"))


def order_list(tx, req, uid):
    limit, offset = req.page()
    where, params = "user_id=%s", [uid]
    if req.query.get("status"):
        where += " AND status=%s"
        params.append(req.query["status"][:20])
    if req.query.get("q"):
        q = req.query["q"][:80]
        where += " AND (service_name ILIKE %s OR target ILIKE %s OR id::text=%s)"
        params += [_like(q), _like(q), q.lstrip("#")]
    return {"items": tx.all(f"SELECT {orders.CUSTOMER_COLUMNS} FROM orders WHERE {where} ORDER BY id DESC LIMIT {limit} OFFSET {offset}", *params)}


def order_get(tx, req, uid):
    return orders.view(tx, _id(req), uid)


def order_action(kind):
    def handler(req):
        with db.transaction() as tx:
            uid, _ = _auth(tx, req, restricted=True)
            orders.view(tx, _id(req), uid)
        oid = _id(req)
        rate_limit(f"{kind}:{uid}", 10, 600)
        if kind == "refresh":
            orders.sync_orders(req.cfg, [oid])
        elif kind == "refill":
            orders.request_refill(req.cfg, uid, oid)
        else:
            orders.request_cancel(req.cfg, uid, oid)
        with db.transaction() as tx:
            return orders.view(tx, oid, uid)
    return handler


def wallet_summary(tx, req, uid):
    t = tx.one("SELECT COALESCE(SUM(amount) FILTER (WHERE type='deposit'),0) AS deposits, "
               "COALESCE(-SUM(amount) FILTER (WHERE type IN ('order_payment','refund')),0) AS spending "
               "FROM wallet_transactions WHERE user_id=%s", uid)
    return {"balance": tx.val("SELECT balance FROM wallets WHERE user_id=%s", uid),
            "total_deposits": t["deposits"], "total_spending": t["spending"]}


def transactions(tx, req, uid):
    limit, offset = req.page()
    return {"items": tx.all("SELECT id, type, amount, balance_after, description, 'Completed' AS status, created_at "
                            f"FROM wallet_transactions WHERE user_id=%s ORDER BY id DESC LIMIT {limit} OFFSET {offset}", uid)}


def deposit_create(req):
    with db.transaction() as tx:
        uid, _ = _auth(tx, req, restricted=True)
    rate_limit(f"deposit:{uid}", 20, 3600)
    return deposits.create(req.cfg, uid, req.body.get("amount"))


def deposit_submit(req):
    with db.transaction() as tx:
        uid, _ = _auth(tx, req)  # allowed in maintenance: money already sent must be recorded
    return deposits.submit(req.cfg, uid, _id(req), req.body.get("tx_hash"))


def deposit_list(tx, req, uid):
    limit, offset = req.page()
    ids = tx.all(f"SELECT id FROM deposits WHERE user_id=%s ORDER BY id DESC LIMIT {limit} OFFSET {offset}", uid)
    return {"items": [deposits.view(tx, r["id"], uid) for r in ids]}


def deposit_get(tx, req, uid):
    return deposits.view(tx, _id(req), uid)


def notifications(tx, req, uid):
    limit, offset = req.page()
    return {"items": tx.all(
        "SELECT n.id, n.kind, n.title, n.body, n.created_at, r.user_id IS NOT NULL AS read FROM notifications n "
        "LEFT JOIN notification_reads r ON r.notification_id=n.id AND r.user_id=%s "
        "WHERE (n.user_id=%s OR (n.user_id IS NULL AND n.created_at >= (SELECT created_at FROM users WHERE id=%s))) "
        f"AND {WANTED} ORDER BY n.id DESC LIMIT {limit} OFFSET {offset}", uid, uid, uid, uid)}


def notifications_read(tx, req, uid):
    tx.all("INSERT INTO notification_reads(notification_id,user_id) SELECT id, %s FROM notifications "
           "WHERE user_id=%s OR user_id IS NULL ON CONFLICT DO NOTHING", uid, uid)
    return {"ok": True}


def ticket_list(tx, req, uid):
    limit, offset = req.page()
    return {"items": tx.all("SELECT id, category, subject, status, updated_at, created_at FROM support_tickets "
                            f"WHERE user_id=%s ORDER BY updated_at DESC LIMIT {limit} OFFSET {offset}", uid)}


def ticket_create(tx, req, uid):
    category = text(req.body, "category", 1, 40)
    if category not in setting(tx, "support_categories"):
        raise ApiError(422, "invalid", "Choose a category")
    subject, message = text(req.body, "subject", 3, 120), text(req.body, "message", 3, 4000)
    if tx.val("SELECT count(*) FROM support_tickets WHERE user_id=%s AND created_at > now() - interval '1 day'", uid) >= 10:
        raise ApiError(429, "too_many", "Too many tickets today")
    tid = tx.val("INSERT INTO support_tickets(user_id,category,subject) VALUES (%s,%s,%s) RETURNING id", uid, category, subject)
    tx.all("INSERT INTO support_messages(ticket_id,body) VALUES (%s,%s)", tid, message)
    return {"id": tid}


def _ticket(tx, req, uid):
    t = tx.one("SELECT id, category, subject, status, created_at FROM support_tickets WHERE id=%s AND user_id=%s", _id(req), uid)
    if not t:
        raise ApiError(404, "not_found", "Ticket not found")
    return t


def ticket_get(tx, req, uid):
    t = _ticket(tx, req, uid)
    t["attachments"] = tx.all("SELECT id, filename, mime, size, created_at FROM support_attachments WHERE ticket_id=%s ORDER BY id", t["id"])
    t["messages"] = tx.all("SELECT body, admin_id IS NOT NULL AS from_support, created_at FROM support_messages WHERE ticket_id=%s ORDER BY id", t["id"])
    return t


def ticket_reply(tx, req, uid):
    t = _ticket(tx, req, uid)
    if t["status"] == "Closed":
        raise ApiError(409, "closed", "This ticket is closed")
    if tx.val("SELECT count(*) FROM support_messages WHERE ticket_id=%s AND created_at > now() - interval '1 hour'", t["id"]) >= 30:
        raise ApiError(429, "too_many", "Please wait before replying again")
    tx.all("INSERT INTO support_messages(ticket_id,body) VALUES (%s,%s)", t["id"], text(req.body, "message", 1, 4000))
    tx.all("UPDATE support_tickets SET status='Open', updated_at=now() WHERE id=%s", t["id"])
    return ticket_get(tx, req, uid)


def referral_link(tx, req, uid, code):
    """Telegram-made accounts share the bot; everyone else shares the website."""
    bot = telegram.known_username(req.cfg)
    if bot and tx.val("SELECT telegram_signup_id FROM users WHERE id=%s", uid) is not None:
        return f"https://t.me/{bot}?start=ref_{code}"
    return f"{req.cfg.public_url}/r/{code}" if req.cfg.public_url else ""


def profile(tx, req, uid):
    u = tx.one("SELECT email, name, referral_code, notifications_enabled, marketing_email, email_verified, created_at, password_set, totp_enabled FROM users WHERE id=%s", uid)
    if not u["password_set"]:
        u["email"] = ""
    u["referral_link"] = referral_link(tx, req, uid, u["referral_code"])
    tg = tx.one("SELECT telegram_id, username FROM telegram_links WHERE user_id=%s", uid)
    u["telegram_linked"] = bool(tg)
    u["telegram"] = {"id": str(tg["telegram_id"]), "username": tg["username"]} if tg else None
    return u


def profile_update(tx, req, uid):
    if "name" in req.body:
        tx.all("UPDATE users SET name=%s WHERE id=%s", text(req.body, "name", 0, 80), uid)
    if "notifications_enabled" in req.body:
        tx.all("UPDATE users SET notifications_enabled=%s WHERE id=%s", req.body["notifications_enabled"] is True, uid)
    if "marketing_email" in req.body:
        tx.all("UPDATE users SET marketing_email=%s WHERE id=%s", req.body["marketing_email"] is True, uid)
    return profile(tx, req, uid)


def change_password(tx, req, uid):
    new = password_of(req.body, "new_password")
    stored = tx.val("SELECT password_hash FROM users WHERE id=%s", uid)
    if not check_password(str(req.body.get("current_password", ""))[:128], stored):
        raise ApiError(403, "bad_password", "Current password is incorrect")
    tx.all("UPDATE users SET password_hash=%s WHERE id=%s", hash_password(new), uid)
    tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='user' AND subject_id=%s AND id<>%s", uid, req.sid)
    telegram.unlink(tx, uid)
    return {"ok": True}


def referrals(tx, req, uid):
    s = tx.one("SELECT count(*) AS invited FROM referrals WHERE referrer_id=%s", uid)
    s.update(tx.one("SELECT count(DISTINCT referee_id) AS rewarded, COALESCE(SUM(amount),0) AS earned FROM referral_rewards WHERE referrer_id=%s", uid))
    s["history"] = tx.all("SELECT u.name, r.tag, r.blocked, r.created_at AS joined_at, "
                          "(SELECT sum(amount) FROM referral_rewards w WHERE w.referee_id=r.referee_id) AS amount "
                          "FROM referrals r JOIN users u ON u.id=r.referee_id WHERE r.referrer_id=%s ORDER BY r.created_at DESC LIMIT 100", uid)
    s["percent"] = setting(tx, "referral_percent")
    s["enabled"], s["reward"] = setting(tx, "referral_enabled"), setting(tx, "referral_reward")
    s.update({k: v for k, v in profile(tx, req, uid).items() if k in ("referral_code", "referral_link")})
    return s


def loyalty(tx, req, uid):
    rewards.expire_points(tx, uid)
    a = tx.one("SELECT points, lifetime_points FROM loyalty_accounts WHERE user_id=%s", uid)
    tiers = [t for t in setting(tx, "loyalty_tiers") if a["lifetime_points"] >= t["min_points"]]
    a.update({"enabled": setting(tx, "loyalty_enabled"), "tier": max(tiers, key=lambda t: t["min_points"])["name"] if tiers else "",
              "points_per_usd_redeem": setting(tx, "loyalty_points_per_usd_redeem"), "min_redeem": setting(tx, "loyalty_min_redeem"),
              "history": tx.all("SELECT points, description, created_at FROM loyalty_transactions WHERE user_id=%s ORDER BY id DESC LIMIT 100", uid)})
    return a


def loyalty_redeem(tx, req, uid):
    request_id = str(req.body.get("request_id") or uuid.uuid4())[:60]
    rewards.redeem(tx, uid, integer(req.body.get("points"), "points", 1), request_id)
    return loyalty(tx, req, uid)


def get(path, fn):
    return route(B + path, "GET", authed(fn))


def post(path, fn, restricted=False):
    return route(B + path, "POST", authed(fn, restricted))


ROUTES = [
    get("/platforms", platforms),
    route(B + "/config", "GET", config),
    get("/dashboard", dashboard), get("/categories", categories), get("/services", services), get("/services/{id}", service),
    post("/orders/quote", order_quote, restricted=True), route(B + "/orders", "POST", order_create),
    get("/orders", order_list), get("/orders/{id}", order_get),
    *[route(B + "/orders/{id}/" + k, "POST", order_action(k)) for k in ("refresh", "refill", "cancel")],
    get("/wallet", wallet_summary), get("/transactions", transactions),
    route(B + "/deposits", "POST", deposit_create), route(B + "/deposits/{id}/submit", "POST", deposit_submit),
    get("/deposits", deposit_list), get("/deposits/{id}", deposit_get), get("/deposits/{id}/qr", deposit_qr),
    get("/notifications", notifications), post("/notifications/read", notifications_read),
    get("/tickets", ticket_list), post("/tickets", ticket_create), get("/tickets/{id}", ticket_get), post("/tickets/{id}/reply", ticket_reply),
    get("/profile", profile), post("/profile", profile_update), post("/profile/password", change_password),
    get("/referrals", referrals), get("/loyalty", loyalty), post("/loyalty/redeem", loyalty_redeem, restricted=True),
]
