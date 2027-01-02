"""Config, errors, security primitives, settings and small shared helpers."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation

import jwt
from cryptography.fernet import Fernet, InvalidToken

from .database import db


class Config:
    def __init__(self, env=None):
        e = os.environ if env is None else env
        self.database_url = e.get("DATABASE_URL", "")
        self.jwt_secret = e.get("JWT_SECRET", "")
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set and at least 32 characters")
        self.settings_key = e.get("SETTINGS_ENCRYPTION_KEY") or self.jwt_secret
        self.admin_email = e.get("ADMIN_EMAIL", "").strip().lower()
        self.admin_password = e.get("ADMIN_PASSWORD", "")
        self.provider_url = e.get("SMM_PROVIDER_API_URL", "")
        self.provider_key = e.get("SMM_PROVIDER_API_KEY", "")
        self.receiving_address = e.get("USDT_BEP20_RECEIVING_ADDRESS", "")
        self.rpc_url = e.get("BSC_RPC_URL", "")
        self.usdt_contract = e.get("USDT_BEP20_CONTRACT_ADDRESS") or "0x55d398326f99059fF775485246999027B3197955"
        self.confirmations = int(e.get("BSC_CONFIRMATIONS") or "15")
        self.public_url = e.get("PUBLIC_BASE_URL", "").rstrip("/")
        self.require_verification = e.get("REQUIRE_EMAIL_VERIFICATION", "false").lower() == "true"
        self.cors_origins = [o.strip() for o in e.get("CORS_ORIGINS", "").split(",") if o.strip()]
        self.sync_seconds = int(e.get("SYNC_INTERVAL_SECONDS") or "60")
        self.order_sync_seconds = max(10, int(e.get("ORDER_SYNC_SECONDS") or "15"))
        self.resend_key = e.get("RESEND_API_KEY", "")
        self.smtp_host = e.get("SMTP_HOST", "")
        self.smtp_port = int(e.get("SMTP_PORT") or "587")
        self.smtp_user = e.get("SMTP_USER", "")
        self.smtp_password = e.get("SMTP_PASSWORD", "")
        self.mail_from = e.get("MAIL_FROM", "")
        self.telegram_token = e.get("TELEGRAM_BOT_TOKEN", "").strip()
        self.telegram_url = e.get("TELEGRAM_WEBAPP_URL", "").strip()


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ---------- money ----------
CENT6 = Decimal("0.000001")


def dec(value, field="amount", minimum=None, maximum=None):
    if isinstance(value, bool) or value is None:
        raise ApiError(422, "invalid", f"{field} is required")
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation:
        raise ApiError(422, "invalid", f"{field} must be a number")
    if not d.is_finite() or abs(d) > Decimal("1000000000"):
        raise ApiError(422, "invalid", f"{field} is out of range")
    if (minimum is not None and d < minimum) or (maximum is not None and d > maximum):
        raise ApiError(422, "invalid", f"{field} is out of range")
    return d


def money(d):
    return Decimal(d).quantize(CENT6, rounding=ROUND_HALF_UP)


def money_up(d):
    return Decimal(d).quantize(CENT6, rounding=ROUND_UP)


# ---------- validation ----------
def now():
    return datetime.now(timezone.utc)


def text(body, field, minimum=1, maximum=200):
    v = body.get(field)
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise ApiError(422, "invalid", f"{field} must be text")
    v = v.strip()
    if not minimum <= len(v) <= maximum or "\x00" in v:
        raise ApiError(422, "invalid", f"{field} must be {minimum}-{maximum} characters")
    return v


def integer(value, field, minimum=0, maximum=2_000_000_000):
    try:
        if isinstance(value, (bool, float)):
            raise ValueError
        n = int(str(value).strip())
    except ValueError:
        raise ApiError(422, "invalid", f"{field} must be a whole number")
    if not minimum <= n <= maximum:
        raise ApiError(422, "invalid", f"{field} must be between {minimum} and {maximum}")
    return n


def email_of(body):
    e = text(body, "email", 5, 254).lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
        raise ApiError(422, "invalid", "Enter a valid email address")
    return e


def password_of(body, field="password"):
    p = body.get(field)
    if not isinstance(p, str) or not 8 <= len(p) <= 128:
        raise ApiError(422, "invalid", "Password must be 8-128 characters")
    return p


# ---------- passwords and tokens ----------
def hash_password(p):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(p.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def check_password(p, stored):
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(p.encode(), salt=base64.b64decode(salt), n=2**15, r=8, p=1, maxmem=2**26)
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, AttributeError):
        return False


DUMMY_HASH = hash_password("timing-equaliser-value")


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def access_token(cfg, kind, subject_id, session_id):
    return jwt.encode({"sub": str(subject_id), "sid": session_id, "typ": kind,
                       "exp": now() + timedelta(minutes=15)}, cfg.jwt_secret, algorithm="HS256")


def new_session(tx, cfg, kind, subject_id, ip, days):
    refresh = secrets.token_urlsafe(48)
    sid = tx.val("INSERT INTO sessions(kind,subject_id,refresh_hash,expires_at,ip) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                 kind, subject_id, sha(refresh), now() + timedelta(days=days), ip)
    return {"access_token": access_token(cfg, kind, subject_id, sid), "refresh_token": refresh}


def rotate_session(tx, cfg, kind, refresh):
    h = sha(refresh)
    s = tx.one("SELECT * FROM sessions WHERE kind=%s AND (refresh_hash=%s OR previous_hash=%s) FOR UPDATE", kind, h, h)
    if not s or s["revoked_at"] or s["expires_at"] < now():
        return None
    if s["previous_hash"] == h:
        # A rotated token was replayed: kill the session (committed by the caller).
        tx.all("UPDATE sessions SET revoked_at=now() WHERE id=%s", s["id"])
        return None
    new = secrets.token_urlsafe(48)
    tx.all("UPDATE sessions SET previous_hash=refresh_hash, refresh_hash=%s WHERE id=%s", sha(new), s["id"])
    return {"access_token": access_token(cfg, kind, s["subject_id"], s["id"]), "refresh_token": new,
            "subject_id": s["subject_id"]}


def authenticate(tx, cfg, kind, header):
    if not header or not header.startswith("Bearer "):
        raise ApiError(401, "unauthorized", "Please sign in")
    try:
        claims = jwt.decode(header[7:], cfg.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub", "sid"]})
    except jwt.PyJWTError:
        raise ApiError(401, "token_expired", "Session expired")
    if claims.get("typ") != kind:
        raise ApiError(401, "unauthorized", "Please sign in")
    s = tx.one("SELECT 1 AS ok FROM sessions WHERE id=%s AND kind=%s AND subject_id=%s AND revoked_at IS NULL AND expires_at>now()",
               claims["sid"], kind, int(claims["sub"]))
    if not s:
        raise ApiError(401, "unauthorized", "Please sign in")
    return int(claims["sub"]), claims["sid"]


def rate_limit(bucket, limit, seconds):
    """Counted in its own transaction so failed requests still count."""
    with db.transaction() as tx:
        cutoff = now() - timedelta(seconds=seconds)
        hits = tx.val(
            "INSERT INTO rate_limits AS r(bucket,window_start,hits) VALUES (%s,now(),1) "
            "ON CONFLICT (bucket) DO UPDATE SET "
            "hits = CASE WHEN r.window_start < %s THEN 1 ELSE r.hits+1 END, "
            "window_start = CASE WHEN r.window_start < %s THEN now() ELSE r.window_start END "
            "RETURNING hits", bucket[:300], cutoff, cutoff)
    if hits > limit:
        raise ApiError(429, "rate_limited", "Too many attempts. Please wait and try again.")


# ---------- encrypted integration secrets ----------
def _fernet(cfg):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"aurevan-settings" + cfg.settings_key.encode()).digest()))


def set_secret(tx, cfg, key, value):
    tx.all("INSERT INTO integration_settings(key,value_encrypted) VALUES (%s,%s) "
           "ON CONFLICT (key) DO UPDATE SET value_encrypted=excluded.value_encrypted, updated_at=now()",
           key, _fernet(cfg).encrypt(value.encode()).decode())


def get_secret(tx, cfg, key, default=""):
    v = tx.val("SELECT value_encrypted FROM integration_settings WHERE key=%s", key)
    if v is None:
        return default
    try:
        return _fernet(cfg).decrypt(v.encode()).decode()
    except InvalidToken:
        raise ApiError(500, "configuration", "Stored integration settings cannot be read. Save them again.")


# ---------- system settings ----------
DEFAULTS = {
    "maintenance": False,
    "maintenance_message": "AUREVAN SMM is being upgraded. Please check back shortly.",
    "default_markup_percent": "50",
    "cost_to_usd_rate": "",
    "min_deposit": "1",
    "max_deposit": "10000",
    "referral_enabled": False,
    "referral_reward": "0",
    "referral_min_order": "1",
    "referral_max_rewards": 50,
    "referral_percent": "0",
    "order_rules": "Check the link before you order. The account or post must be public.\n"
                   "Do not order the same link again until the first order has finished.\n"
                   "A link that is wrong, private or deleted cannot be delivered.",
    "bot_welcome": "Welcome to AUREVAN SMM.",
    "loyalty_enabled": False,
    "loyalty_points_per_usd": "1",
    "loyalty_points_per_usd_redeem": 100,
    "loyalty_min_redeem": 100,
    "loyalty_daily_redeem_limit": 10000,
    "loyalty_expiry_days": 365,
    "loyalty_tiers": [],
    "privacy_policy": "",
    "terms": "",
    "about": "AUREVAN SMM — social media marketing services.",
    "support_categories": ["Order", "Deposit", "Account", "Other"],
}


def setting(tx, key):
    v = tx.val("SELECT value FROM system_settings WHERE key=%s", key)
    return DEFAULTS[key] if v is None else json.loads(v)


def put_setting(tx, key, value):
    tx.all("INSERT INTO system_settings(key,value) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=excluded.value",
           key, json.dumps(value))


def audit(tx, actor_kind, actor_id, action, target=None, detail=None, ip=None):
    tx.all("INSERT INTO audit_logs(actor_kind,actor_id,action,target,detail,ip) VALUES (%s,%s,%s,%s,%s,%s)",
           actor_kind, actor_id, action, None if target is None else str(target),
           None if detail is None else str(detail)[:1000], ip)


def notify_user(tx, user_id, kind, title, body):
    """For one customer. Reseller-owned records have no user, and None must never broadcast."""
    if user_id is not None:
        notify(tx, user_id, kind, title, body)


def notify(tx, user_id, kind, title, body, admin_id=None):
    tx.all("INSERT INTO notifications(user_id,kind,title,body,created_by) VALUES (%s,%s,%s,%s,%s)",
           user_id, kind, title, body, admin_id)
