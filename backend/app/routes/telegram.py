import hmac

from ..core import ApiError, audit, new_session, rate_limit
from ..database import db
from ..services import telegram
from .auth import SESSION_DAYS
from .common import route
from .customer import authed


def webhook(req):
    given = req.headers.get("x-telegram-bot-api-secret-token", "")
    if not telegram.configured(req.cfg) or not hmac.compare_digest(given.encode(), telegram.webhook_secret(req.cfg).encode()):
        raise ApiError(403, "forbidden", "Forbidden")
    telegram.handle_update(req.cfg, req.body)
    return {"ok": True}


def login(req):
    """Signs in the customer who previously linked this verified Telegram account."""
    rate_limit(f"tg-login:{req.ip}", 30, 900)
    tg = telegram.verify_init_data(req.cfg, req.body.get("init_data"))
    with db.transaction() as tx:
        u = tx.one("SELECT u.id, u.status, u.email_verified FROM telegram_links l JOIN users u ON u.id=l.user_id WHERE l.telegram_id=%s", tg["id"])
        if not u:
            raise ApiError(404, "not_linked", "Sign in or create an account, then link this Telegram account.")
        if u["status"] != "active":
            raise ApiError(403, "suspended", "This account is suspended. Contact support.")
        if req.cfg.require_verification and not u["email_verified"]:
            raise ApiError(403, "unverified", "Verify your email first")
        telegram.remember_chat(tx, u["id"], tg["id"])
        return new_session(tx, req.cfg, "user", u["id"], req.ip, SESSION_DAYS)


def link(tx, req, uid):
    """Needs both proofs at once: a signed-in session and Telegram's signature."""
    tg = telegram.verify_init_data(req.cfg, req.body.get("init_data"))
    owner = tx.val("SELECT user_id FROM telegram_links WHERE telegram_id=%s FOR UPDATE", tg["id"])
    if owner is not None and owner != uid:
        raise ApiError(409, "already_linked", "This Telegram account is linked to another AUREVAN account")
    telegram.unlink(tx, uid)
    tx.all("INSERT INTO telegram_links(telegram_id,user_id,username) VALUES (%s,%s,%s)", tg["id"], uid, str(tg.get("username") or "")[:64])
    telegram.remember_chat(tx, uid, tg["id"])
    audit(tx, "user", uid, "telegram.link", uid, ip=req.ip)
    return {"ok": True}


def unlink(tx, req, uid):
    telegram.unlink(tx, uid)
    audit(tx, "user", uid, "telegram.unlink", uid, ip=req.ip)
    return {"ok": True}


ROUTES = [
    route("/api/telegram/webhook", "POST", webhook),
    route("/api/v1/auth/telegram", "POST", login),
    route("/api/v1/telegram/link", "POST", authed(link)),
    route("/api/v1/telegram/unlink", "POST", authed(unlink)),
]
