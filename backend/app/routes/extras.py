"""Attachments, reseller administration and campaigns."""
import ipaddress
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal

import jwt
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from starlette.routing import Route

from ..core import ApiError, audit, authenticate, dec, integer, notify, now, rate_limit, setting, text
from ..database import db
from ..services import campaigns, mailer, push, wallet, telegram
from .admin import G, P, _admin, _id, _log, _page, _search
from .common import read_form, reply
from .reseller import key_hash

MAX_FILE = 2 * 1024 * 1024


def sniff(data):
    """The type comes from the file's own bytes, never from the client."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf", "pdf"
    raise ApiError(415, "file_type", "Only PNG, JPEG, WEBP images and PDF documents are accepted")


def save_attachment(tx, ticket_id, admin_id, name, data):
    mime, ext = sniff(data)
    stem = re.sub(r"[^A-Za-z0-9 _-]", "", name.rsplit(".", 1)[0])[:60].strip() or "attachment"
    if tx.val("SELECT count(*) FROM support_attachments WHERE ticket_id=%s", ticket_id) >= 10:
        raise ApiError(429, "too_many", "This ticket already has 10 attachments")
    aid = tx.val("INSERT INTO support_attachments(ticket_id,admin_id,filename,mime,size,data) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                 ticket_id, admin_id, f"{stem}.{ext}", mime, len(data), data)
    tx.all("UPDATE support_tickets SET updated_at=now() WHERE id=%s", ticket_id)
    return {"id": aid, "filename": f"{stem}.{ext}", "mime": mime, "size": len(data)}


def _ticket_of(tx, cfg, header, tid):
    uid, _ = authenticate(tx, cfg, "user", header)
    t = tx.one("SELECT t.id, t.status, u.status AS account FROM support_tickets t JOIN users u ON u.id=t.user_id WHERE t.id=%s AND t.user_id=%s FOR UPDATE OF t", tid, uid)
    if not t or t["account"] != "active":
        raise ApiError(404, "not_found", "Ticket not found")
    return t


async def upload(request):
    try:
        tid = integer(request.path_params["id"], "id", 1)
        cfg, header = request.app.state.cfg, request.headers.get("authorization")

        def check():
            with db.transaction() as tx:
                return _ticket_of(tx, cfg, header, tid)

        # Authorise before reading the upload.
        await run_in_threadpool(check)
        form = await read_form(request, MAX_FILE + 4096, files=True)
        if "file" not in form or not isinstance(form["file"], tuple):
            raise ApiError(422, "invalid", "Choose a file")
        name, data = form["file"]
        if not data or len(data) > MAX_FILE:
            raise ApiError(413, "too_large", "Files must be 2 MB or smaller")

        def store():
            with db.transaction() as tx:
                if _ticket_of(tx, cfg, header, tid)["status"] == "Closed":
                    raise ApiError(409, "closed", "This ticket is closed")
                return save_attachment(tx, tid, None, name, data)

        return reply(await run_in_threadpool(store))
    except ApiError as e:
        return reply({"error": {"code": e.code, "message": e.message}}, e.status)


def _file(row):
    if not row:
        raise ApiError(404, "not_found", "File not found")
    return Response(row["data"], media_type=row["mime"], headers={
        "content-disposition": f'attachment; filename="{row["filename"]}"', "cache-control": "no-store"})


def file_link(request):
    """A five-minute URL for one attachment: Telegram downloads files by URL and cannot send headers."""
    try:
        aid = integer(request.path_params["id"], "id", 1)
        cfg = request.app.state.cfg
        with db.transaction() as tx:
            uid, _ = authenticate(tx, cfg, "user", request.headers.get("authorization"))
            if not tx.one("SELECT 1 AS x FROM support_attachments a JOIN support_tickets t ON t.id=a.ticket_id WHERE a.id=%s AND t.user_id=%s", aid, uid):
                raise ApiError(404, "not_found", "File not found")
        token = jwt.encode({"typ": "file", "aid": aid, "exp": int(now().timestamp()) + 300}, cfg.jwt_secret, algorithm="HS256")
        return reply({"path": f"/api/v1/files/{token}"})
    except ApiError as e:
        return reply({"error": {"code": e.code, "message": e.message}}, e.status)


def signed_file(request):
    try:
        try:
            claims = jwt.decode(request.path_params["token"], request.app.state.cfg.jwt_secret, algorithms=["HS256"], options={"require": ["exp"]})
        except jwt.PyJWTError:
            raise ApiError(404, "not_found", "This link has expired")
        if claims.get("typ") != "file":
            raise ApiError(404, "not_found", "File not found")
        with db.transaction() as tx:
            response = _file(tx.one("SELECT filename, mime, data FROM support_attachments WHERE id=%s", claims["aid"]))
        response.headers["access-control-allow-origin"] = "https://web.telegram.org"
        return response
    except ApiError as e:
        return reply({"error": {"code": e.code, "message": e.message}}, e.status)


def download(kind):
    def endpoint(request):
        try:
            aid = integer(request.path_params["id"], "id", 1)
            with db.transaction() as tx:
                cfg, header = request.app.state.cfg, request.headers.get("authorization")
                if kind == "admin":
                    class Req:
                        pass
                    req = Req()
                    req.cfg, req.headers = cfg, {"authorization": header}
                    _admin(tx, req, "support.manage")
                    return _file(tx.one("SELECT filename, mime, data FROM support_attachments WHERE id=%s", aid))
                uid, _ = authenticate(tx, cfg, "user", header)
                return _file(tx.one("SELECT a.filename, a.mime, a.data FROM support_attachments a JOIN support_tickets t ON t.id=a.ticket_id "
                                    "WHERE a.id=%s AND t.user_id=%s", aid, uid))
        except ApiError as e:
            return reply({"error": {"code": e.code, "message": e.message}}, e.status)
    return endpoint


def profile_photo(request):
    """The signed-in customer's own Telegram photo, if their account is linked."""
    try:
        cfg = request.app.state.cfg
        with db.transaction() as tx:
            uid, _ = authenticate(tx, cfg, "user", request.headers.get("authorization"))
            telegram_id = tx.val("SELECT telegram_id FROM telegram_links WHERE user_id=%s", uid)
        rate_limit(f"photo:{uid}", 30, 600)
        data = telegram.profile_photo(cfg, telegram_id) if telegram_id and telegram.configured(cfg) else None
        if not data:
            raise ApiError(404, "no_photo", "No photo")
        return Response(data, media_type="image/jpeg", headers={"cache-control": "private, max-age=3600"})
    except ApiError as e:
        return reply({"error": {"code": e.code, "message": e.message}}, e.status)


# ---------- resellers ----------
def reseller_list(tx, req, aid):
    where, params = _search(req, "r.name", "r.email", "r.website", "r.id")
    if req.query.get("status"):
        where += " AND r.status=%s"
        params.append(req.query["status"][:20])
    return {"items": tx.all("SELECT r.id, r.name, r.email, r.website, r.status, w.balance, r.created_at FROM resellers r "
                            f"JOIN reseller_wallets w ON w.reseller_id=r.id WHERE {where} ORDER BY r.id DESC {_page(req)}", *params)}


def reseller_get(tx, req, aid):
    rid = _id(req)
    r = tx.one("SELECT r.*, w.balance FROM resellers r JOIN reseller_wallets w ON w.reseller_id=r.id WHERE r.id=%s", rid)
    if not r:
        raise ApiError(404, "not_found", "Reseller not found")
    r["keys"] = tx.all("SELECT id, prefix, created_at, last_used_at, revoked_at FROM reseller_keys WHERE reseller_id=%s ORDER BY id DESC LIMIT 20", rid)
    r["ledger"] = tx.all("SELECT type, amount, balance_after, description, admin_id, created_at FROM reseller_transactions WHERE reseller_id=%s ORDER BY id DESC LIMIT 100", rid)
    r["orders"] = tx.all("SELECT id, service_name, quantity, charge, refunded, status, sync_problem, created_at FROM orders WHERE reseller_id=%s ORDER BY id DESC LIMIT 50", rid)
    r["deposits"] = tx.all("SELECT id, pay_amount, status, tx_hash, created_at FROM deposits WHERE reseller_id=%s ORDER BY id DESC LIMIT 50", rid)
    r["prices"] = tx.all("SELECT p.service_id, s.display_name, p.price_per_1000 FROM reseller_prices p JOIN services s ON s.id=p.service_id WHERE p.reseller_id=%s ORDER BY p.service_id", rid)
    r["usage"] = tx.all("SELECT day::text AS day, action, calls, errors FROM reseller_usage WHERE reseller_id=%s AND day > CURRENT_DATE - 30 ORDER BY day DESC, action", rid)
    return r


def reseller_update(tx, req, aid):
    rid, b = _id(req), req.body
    if not tx.one("SELECT 1 AS x FROM resellers WHERE id=%s FOR UPDATE", rid):
        raise ApiError(404, "not_found", "Reseller not found")
    changes = {}
    if b.get("user_email"):
        uid = tx.val("SELECT id FROM users WHERE email=%s", str(b["user_email"]).strip().lower())
        if not uid or tx.one("SELECT 1 AS x FROM resellers WHERE user_id=%s AND id<>%s", uid, rid):
            raise ApiError(422, "invalid", "No such customer, or that customer already has API access")
        changes["user_id"] = uid
    if "status" in b:
        if b["status"] not in ("active", "suspended", "rejected"):
            raise ApiError(422, "invalid", "Invalid status")
        changes["status"] = b["status"]
    for k, fn in (("markup_percent", lambda v: dec(v, "markup_percent", Decimal(0), Decimal(10000))),
                  ("daily_order_limit", lambda v: integer(v, "daily_order_limit")),
                  ("daily_spend_limit", lambda v: dec(v, "daily_spend_limit", Decimal(0)))):
        if k in b:
            changes[k] = None if b[k] in (None, "") else fn(b[k])
    if "rate_per_minute" in b:
        changes["rate_per_minute"] = integer(b["rate_per_minute"], "rate_per_minute", 1, 600)
    if "allowed_ips" in b:
        value = text(b, "allowed_ips", 0, 1000)
        try:
            [ipaddress.ip_network(x.strip(), strict=False) for x in value.split(",") if x.strip()]
        except ValueError:
            raise ApiError(422, "invalid", "IP restrictions must be addresses or CIDR ranges, comma separated")
        changes["allowed_ips"] = value
    if changes:
        tx.all(f"UPDATE resellers SET {', '.join(k + '=%s' for k in changes)} WHERE id=%s", *changes.values(), rid)
    _log(tx, req, aid, "reseller.update", rid, str(b)[:300])
    return reseller_get(tx, req, aid)


def key_create(tx, req, aid):
    """Creating a key with rotate=true revokes the others. The plaintext is returned only here."""
    rid = _id(req)
    if tx.val("SELECT status FROM resellers WHERE id=%s FOR UPDATE", rid) != "active":
        raise ApiError(409, "not_active", "Approve the reseller first")
    if req.body.get("rotate") is True:
        tx.all("UPDATE reseller_keys SET revoked_at=now() WHERE reseller_id=%s AND revoked_at IS NULL", rid)
    if tx.val("SELECT count(*) FROM reseller_keys WHERE reseller_id=%s AND revoked_at IS NULL", rid) >= 3:
        raise ApiError(409, "too_many", "Revoke a key first (maximum 3 active)")
    key = "aur_" + secrets.token_urlsafe(32)
    tx.all("INSERT INTO reseller_keys(reseller_id,prefix,key_hash) VALUES (%s,%s,%s)", rid, key[:10], key_hash(key))
    _log(tx, req, aid, "reseller.key_create", rid, key[:10])
    return {"key": key}


def key_revoke(tx, req, aid):
    tx.all("UPDATE reseller_keys SET revoked_at=now() WHERE id=%s AND revoked_at IS NULL", _id(req))
    _log(tx, req, aid, "reseller.key_revoke", _id(req))
    return {"ok": True}


def reseller_adjust(tx, req, aid):
    rid = _id(req)
    amount = dec(req.body.get("amount"), "Amount", Decimal("-100000"), Decimal("100000"))
    reason, request_id = text(req.body, "reason", 5, 300), text(req.body, "request_id", 8, 60)
    if amount == 0:
        raise ApiError(422, "invalid", "Amount cannot be zero")
    if wallet.post_reseller(tx, rid, amount, "admin_adjustment", f"admin:{request_id}", reason, aid):
        _log(tx, req, aid, "reseller.wallet_adjust", rid, f"{amount}: {reason}")
    return reseller_get(tx, req, aid)


def reseller_price_save(tx, req, aid):
    rid, sid = _id(req), integer(req.body.get("service_id"), "service_id", 1)
    if not tx.one("SELECT 1 AS x FROM services WHERE id=%s", sid):
        raise ApiError(422, "invalid", "Unknown service ID")
    price = req.body.get("price_per_1000")
    if price in (None, ""):
        tx.all("DELETE FROM reseller_prices WHERE reseller_id=%s AND service_id=%s", rid, sid)
    else:
        tx.all("INSERT INTO reseller_prices(reseller_id,service_id,price_per_1000) VALUES (%s,%s,%s) ON CONFLICT (reseller_id,service_id) "
               "DO UPDATE SET price_per_1000=excluded.price_per_1000", rid, sid, dec(price, "price", Decimal("0.000001"), Decimal(100000)))
    _log(tx, req, aid, "reseller.price", rid, f"service {sid}: {price}")
    return reseller_get(tx, req, aid)


def reseller_usage(tx, req, aid):
    return {"items": tx.all("SELECT r.id, r.name, SUM(u.calls) AS calls, SUM(u.errors) AS errors, MAX(u.day)::text AS last_day FROM reseller_usage u "
                            f"JOIN resellers r ON r.id=u.reseller_id WHERE u.day > CURRENT_DATE - 30 GROUP BY r.id, r.name ORDER BY calls DESC {_page(req)}")}


# ---------- campaigns ----------
def campaign_list(tx, req, aid):
    return {"items": tx.all("SELECT c.*, "
                            "(SELECT count(*) FROM campaign_deliveries d WHERE d.campaign_id=c.id) AS total, "
                            "(SELECT count(*) FROM campaign_deliveries d WHERE d.campaign_id=c.id AND d.status='sent') AS sent, "
                            "(SELECT count(*) FROM campaign_deliveries d WHERE d.campaign_id=c.id AND d.status='failed') AS failed, "
                            "(SELECT count(*) FROM campaign_deliveries d WHERE d.campaign_id=c.id AND d.status='skipped') AS skipped "
                            f"FROM campaigns c ORDER BY c.id DESC {_page(req)}")}


def campaign_save(tx, req, aid):
    """action: draft | schedule | send"""
    b = req.body
    title, body = text(b, "title", 2, 100), text(b, "body", 2, 1000)
    segment, action = b.get("segment", "all"), b.get("action", "draft")
    channels = [c for c in ("inapp", "push", "email") if b.get(c) is True]
    if segment not in campaigns.SEGMENTS or action not in ("draft", "schedule", "send") or not channels:
        raise ApiError(422, "invalid", "Choose a target group, an action and at least one channel")
    if action != "draft":
        if "push" in channels and not push.configured(req.cfg):
            raise ApiError(409, "not_configured", "Telegram is not configured (TELEGRAM_BOT_TOKEN)")
        if "email" in channels and not mailer.configured(req.cfg):
            raise ApiError(409, "not_configured", "Email is not configured")
    when = None
    if action == "send":
        when = now()
    elif action == "schedule":
        try:
            when = datetime.fromisoformat(str(b.get("scheduled_at", "")).replace("Z", "+00:00"))
        except ValueError:
            raise ApiError(422, "invalid", "Give the date as YYYY-MM-DD HH:MM (UTC)")
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    status = "draft" if action == "draft" else "scheduled"
    values = (title, body, segment, ",".join(channels), status, when)
    if b.get("id"):
        cid = integer(b["id"], "id", 1)
        if tx.val("SELECT status FROM campaigns WHERE id=%s FOR UPDATE", cid) not in ("draft", "scheduled"):
            raise ApiError(409, "locked", "A campaign that started sending cannot be changed")
        tx.all("UPDATE campaigns SET title=%s, body=%s, segment=%s, channels=%s, status=%s, scheduled_at=%s WHERE id=%s", *values, cid)
    else:
        cid = tx.val("INSERT INTO campaigns(title,body,segment,channels,status,scheduled_at,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", *values, aid)
    _log(tx, req, aid, f"campaign.{action}", cid, title)
    return {"id": cid}


def campaign_cancel(tx, req, aid):
    cid = _id(req)
    if tx.val("SELECT status FROM campaigns WHERE id=%s FOR UPDATE", cid) not in ("draft", "scheduled", "sending"):
        raise ApiError(409, "locked", "Nothing to cancel")
    tx.all("UPDATE campaigns SET status='canceled' WHERE id=%s", cid)
    _log(tx, req, aid, "campaign.cancel", cid)
    return {"ok": True}


def campaign_failures(tx, req, aid):
    return {"items": tx.all("SELECT u.email, d.channel, d.status, d.attempts, d.error FROM campaign_deliveries d JOIN users u ON u.id=d.user_id "
                            "WHERE d.campaign_id=%s AND d.status IN ('failed','skipped') LIMIT 200", _id(req))}


M = "resellers.manage"
C = "campaigns.manage"
ROUTES = [
    Route("/api/v1/profile/photo", profile_photo),
    Route("/api/v1/tickets/{id}/attachments", upload, methods=["POST"]),
    Route("/api/v1/attachments/{id}", download("user")),
    Route("/api/v1/attachments/{id}/link", file_link), Route("/api/v1/files/{token}", signed_file),
    Route("/api/admin/attachments/{id}", download("admin")),
    G("/resellers", M, reseller_list), G("/resellers/usage", M, reseller_usage), G("/resellers/{id}", M, reseller_get),
    P("/resellers/{id}", M, reseller_update), P("/resellers/{id}/keys", M, key_create), P("/reseller-keys/{id}/revoke", M, key_revoke),
    P("/resellers/{id}/adjust", M, reseller_adjust), P("/resellers/{id}/prices", M, reseller_price_save),
    G("/campaigns", C, campaign_list), P("/campaigns", C, campaign_save), P("/campaigns/{id}/cancel", C, campaign_cancel),
    G("/campaigns/{id}/failures", C, campaign_failures),
]
