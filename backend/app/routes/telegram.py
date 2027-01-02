import hmac
import secrets

from ..core import ApiError, audit, hash_password, new_session, rate_limit
from ..database import db
from ..services import gate, referrals, telegram, twofa
from .auth import ALPHABET, SESSION_DAYS
from .common import route
from .customer import _auth, authed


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
        u = tx.one("SELECT u.* FROM telegram_links l JOIN users u ON u.id=l.user_id WHERE l.telegram_id=%s FOR UPDATE OF u", tg["id"])
        if not u:
            raise ApiError(404, "not_linked", "Sign in or create an account, then link this Telegram account.")
        if u["status"] != "active":
            raise ApiError(403, "suspended", "This account is suspended. Contact support.")
        if req.cfg.require_verification and not u["email_verified"]:
            raise ApiError(403, "unverified", "Verify your email first")
        twofa.require(tx, req.cfg, "user", u, req.body.get("otp"), req.ip)
        twofa.record(tx, "user", u["id"], True, "telegram", req)
        referrals.remember_device(tx, u["id"], req.body.get("device_id"))
        telegram.remember_chat(tx, u["id"], tg["id"])
        tx.all("UPDATE telegram_links SET username=%s WHERE telegram_id=%s", str(tg.get("username") or "")[:64], tg["id"])
        return new_session(tx, req.cfg, "user", u["id"], req.ip, SESSION_DAYS)


def register(req):
    """One tap in the Mini App creates an account from Telegram's signed identity."""
    # Mobile carriers put many people behind one address; each signup still needs Telegram's signature.
    rate_limit(f"tg-register:{req.ip}", 60, 3600)
    tg = telegram.verify_init_data(req.cfg, req.body.get("init_data"))
    ref = str(req.body.get("referral_code") or "").strip().upper()[:20]
    email = f"tg{tg['id']}@telegram.invalid"
    name = " ".join(str(tg.get(k) or "") for k in ("first_name", "last_name")).strip()[:80]
    with db.transaction() as tx:
        tx.all("SELECT pg_advisory_xact_lock(727004, %s)", tg["id"] % 2_000_000_000)
        if tx.one("SELECT 1 AS x FROM telegram_links WHERE telegram_id=%s", tg["id"]):
            raise ApiError(409, "already_linked", "This Telegram account already has an AUREVAN account")
        referrer = None
        if ref:
            referrer = tx.one("SELECT id FROM users WHERE referral_code=%s AND status='active'", ref)
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        user = tx.one("INSERT INTO users(email,name,password_hash,referral_code,email_verified,password_set) "
                      "VALUES (%s,%s,%s,%s,TRUE,FALSE) ON CONFLICT (email) DO NOTHING RETURNING id",
                      email, name, hash_password(secrets.token_urlsafe(32)), code)
        if not user:
            # An empty Telegram-made account left behind after its link moved to an email account: reuse it.
            old = tx.one("SELECT id FROM users WHERE email=%s AND status='active' AND NOT password_set", email)
            if not old:
                raise ApiError(409, "exists", "This Telegram account was used before. Contact support to restore it.")
            tx.all("INSERT INTO telegram_links(telegram_id,user_id,username) VALUES (%s,%s,%s)", tg["id"], old["id"], str(tg.get("username") or "")[:64])
            telegram.remember_chat(tx, old["id"], tg["id"])
            twofa.record(tx, "user", old["id"], True, "telegram", req)
            return new_session(tx, req.cfg, "user", old["id"], req.ip, SESSION_DAYS)
        uid = user["id"]
        tx.all("INSERT INTO wallets(user_id) VALUES (%s)", uid)
        tx.all("INSERT INTO loyalty_accounts(user_id) VALUES (%s)", uid)
        tx.all("UPDATE users SET telegram_signup_id=%s, signup_ip=%s WHERE id=%s", tg["id"], req.ip, uid)
        if referrer:
            referrals.attach(tx, referrer["id"], uid, req.body.get("device_id"), req.ip)
        referrals.remember_device(tx, uid, req.body.get("device_id"))
        tx.all("INSERT INTO telegram_links(telegram_id,user_id,username) VALUES (%s,%s,%s)", tg["id"], uid, str(tg.get("username") or "")[:64])
        telegram.remember_chat(tx, uid, tg["id"])
        audit(tx, "user", uid, "user.register_telegram", uid, ip=req.ip)
        twofa.record(tx, "user", uid, True, "telegram", req)
        return new_session(tx, req.cfg, "user", uid, req.ip, SESSION_DAYS)


def unused_telegram_account(tx, uid):
    """Made automatically by opening the bot and never used, so its link may move to the customer's real account."""
    return bool(tx.val("SELECT NOT password_set"
                       " AND NOT EXISTS (SELECT 1 FROM orders WHERE user_id=u.id)"
                       " AND NOT EXISTS (SELECT 1 FROM wallet_transactions WHERE user_id=u.id)"
                       " AND NOT EXISTS (SELECT 1 FROM deposits WHERE user_id=u.id)"
                       " AND NOT EXISTS (SELECT 1 FROM support_tickets WHERE user_id=u.id)"
                       " AND NOT EXISTS (SELECT 1 FROM resellers WHERE user_id=u.id)"
                       " FROM users u WHERE u.id=%s", uid))


def link(tx, req, uid):
    """Needs both proofs at once: a signed-in session and Telegram's signature."""
    tg = telegram.verify_init_data(req.cfg, req.body.get("init_data"))
    owner = tx.val("SELECT user_id FROM telegram_links WHERE telegram_id=%s FOR UPDATE", tg["id"])
    if owner is not None and owner != uid:
        if not unused_telegram_account(tx, owner):
            raise ApiError(409, "already_linked", "This Telegram account is linked to another AUREVAN account")
        telegram.unlink(tx, owner)
    telegram.unlink(tx, uid)
    tx.all("INSERT INTO telegram_links(telegram_id,user_id,username) VALUES (%s,%s,%s)", tg["id"], uid, str(tg.get("username") or "")[:64])
    telegram.remember_chat(tx, uid, tg["id"])
    audit(tx, "user", uid, "telegram.link", uid, ip=req.ip)
    return {"ok": True}


def unlink(tx, req, uid):
    if not tx.val("SELECT password_set FROM users WHERE id=%s", uid):
        raise ApiError(409, "no_password", "Set an email and password first, or you would lose this account")
    telegram.unlink(tx, uid)
    audit(tx, "user", uid, "telegram.unlink", uid, ip=req.ip)
    return {"ok": True}


def membership(req):
    """Which required chats this customer has not joined. Only Telegram-made accounts are ever asked."""
    with db.transaction() as tx:
        uid, _ = _auth(tx, req)
        referrals.remember_device(tx, uid, req.query.get("device"))
    telegram.bot_username(req.cfg)
    return {"missing": gate.missing_for_user(req.cfg, uid, fresh=req.query.get("fresh") == "true")}


ROUTES = [
    route("/api/v1/telegram/membership", "GET", membership),
    route("/api/telegram/webhook", "POST", webhook),
    route("/api/v1/auth/telegram", "POST", login),
    route("/api/v1/auth/telegram/register", "POST", register),
    route("/api/v1/telegram/link", "POST", authed(link)),
    route("/api/v1/telegram/unlink", "POST", authed(unlink)),
]
