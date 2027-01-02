"""Customer authentication."""
import re
import secrets
from datetime import timedelta

from ..core import (DUMMY_HASH, ApiError, audit, authenticate, check_password, email_of, hash_password, new_session,
                    now, password_of, rate_limit, rotate_session, sha, text)
from ..database import db
from ..services import mailer, telegram, twofa
from .common import route

SESSION_DAYS = 60
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _send_code(req, user_id, email, purpose):
    code = f"{secrets.randbelow(10**8):08d}"
    with db.transaction() as tx:
        tx.all("UPDATE email_codes SET used_at=now() WHERE user_id=%s AND purpose=%s AND used_at IS NULL", user_id, purpose)
        tx.all("INSERT INTO email_codes(user_id,purpose,code_hash,expires_at) VALUES (%s,%s,%s,%s)",
               user_id, purpose, sha(f"{user_id}:{code}"), now() + timedelta(minutes=30))
    what = "password reset" if purpose == "reset" else "email verification"
    if not mailer.send(req.cfg, email, f"AUREVAN SMM {what} code",
                       f"Your {what} code is {code}. It expires in 30 minutes. Ignore this email if you did not ask for it."):
        raise ApiError(503, "email_failed", "The email could not be sent. Email may not be set up yet; contact support.")


def _use_code(user_id, purpose, code):
    """Commits the attempt counter even when the code is wrong."""
    with db.transaction() as tx:
        c = tx.one("SELECT * FROM email_codes WHERE user_id=%s AND purpose=%s AND used_at IS NULL AND expires_at>now() "
                   "ORDER BY id DESC LIMIT 1 FOR UPDATE", user_id, purpose)
        if not c or c["attempts"] >= 5:
            return False
        tx.all("UPDATE email_codes SET attempts=attempts+1 WHERE id=%s", c["id"])
        if c["code_hash"] != sha(f"{user_id}:{code}"):
            return False
        tx.all("UPDATE email_codes SET used_at=now() WHERE id=%s", c["id"])
        return True


def register(req):
    email, password = email_of(req.body), password_of(req.body)
    name = text(req.body, "name", 0, 80)
    device = str(req.body.get("device_id") or "")[:100]
    ref = str(req.body.get("referral_code") or "").strip().upper()[:20]
    rate_limit(f"register:{req.ip}", 10, 3600)
    if req.cfg.require_verification and not mailer.configured(req.cfg):
        raise ApiError(503, "unavailable", "Email is not set up yet, so accounts cannot be verified. Contact support.")
    hashed = hash_password(password)
    with db.transaction() as tx:
        referrer = None
        if ref:
            referrer = tx.one("SELECT id, email, device_hash FROM users WHERE referral_code=%s AND status='active'", ref)
            if not referrer:
                raise ApiError(422, "invalid_referral", "That referral code does not exist")
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        user = tx.one("INSERT INTO users(email,name,password_hash,referral_code,device_hash) VALUES (%s,%s,%s,%s,%s) "
                      "ON CONFLICT (email) DO NOTHING RETURNING id", email, name, hashed, code, sha(device) if device else None)
        if not user:
            raise ApiError(409, "email_taken", "An account with this email already exists")
        uid = user["id"]
        tx.all("INSERT INTO wallets(user_id) VALUES (%s)", uid)
        tx.all("INSERT INTO loyalty_accounts(user_id) VALUES (%s)", uid)
        if referrer:
            def canonical(e):
                local, domain = e.split("@")
                return re.sub(r"\+.*", "", local).replace(".", "") + "@" + domain
            flag = None
            if canonical(referrer["email"]) == canonical(email):
                flag = "Same mailbox as referrer"
            elif device and referrer["device_hash"] == sha(device):
                flag = "Same device as referrer"
            tx.all("INSERT INTO referrals(referee_id,referrer_id,blocked,flag) VALUES (%s,%s,%s,%s)",
                   uid, referrer["id"], flag is not None, flag)
        audit(tx, "user", uid, "user.register", uid, ip=req.ip)
    if req.cfg.require_verification:
        _send_code(req, uid, email, "verify")
        return {"verification_required": True}
    with db.transaction() as tx:
        twofa.record(tx, "user", uid, True, "password", req)
        return new_session(tx, req.cfg, "user", uid, req.ip, SESSION_DAYS)


def login(req):
    email = email_of(req.body)
    password = str(req.body.get("password") or "")[:128]
    rate_limit(f"login-ip:{req.ip}", 30, 900)
    rate_limit(f"login:{email}:{req.ip}", 8, 900)
    with db.transaction() as tx:
        u = tx.one("SELECT * FROM users WHERE email=%s", email)
    ok = check_password(password, u["password_hash"] if u else DUMMY_HASH)
    if not u or not ok:
        if u:
            with db.transaction() as tx:
                twofa.record(tx, "user", u["id"], False, "password", req)
        raise ApiError(401, "bad_credentials", "Email or password is incorrect")
    if u["status"] != "active":
        raise ApiError(403, "suspended", "This account is suspended. Contact support.")
    if req.cfg.require_verification and not u["email_verified"]:
        raise ApiError(403, "unverified", "Verify your email first")
    with db.transaction() as tx:
        u = tx.one("SELECT * FROM users WHERE id=%s FOR UPDATE", u["id"])
        twofa.require(tx, req.cfg, "user", u, req.body.get("otp"), req.ip)
        twofa.record(tx, "user", u["id"], True, "password", req)
        return new_session(tx, req.cfg, "user", u["id"], req.ip, SESSION_DAYS)


def refresh(req):
    token = str(req.body.get("refresh_token") or "")
    rate_limit(f"refresh:{req.ip}", 120, 900)
    with db.transaction() as tx:
        result = rotate_session(tx, req.cfg, "user", token)
        if result and tx.val("SELECT status FROM users WHERE id=%s", result.pop("subject_id")) != "active":
            result = None
    if not result:
        raise ApiError(401, "unauthorized", "Please sign in again")
    return result


def logout(req):
    with db.transaction() as tx:
        _, sid = authenticate(tx, req.cfg, "user", req.headers.get("authorization"))
        tx.all("UPDATE sessions SET revoked_at=now() WHERE id=%s", sid)
    return {"ok": True}


def forgot(req):
    email = email_of(req.body)
    rate_limit(f"forgot-ip:{req.ip}", 10, 3600)
    rate_limit(f"forgot:{email}", 3, 3600)
    if not mailer.configured(req.cfg):
        raise ApiError(503, "unavailable", "Password reset by email is not set up yet. Contact support.")
    with db.transaction() as tx:
        u = tx.one("SELECT id FROM users WHERE email=%s", email)
    if u:
        _send_code(req, u["id"], email, "reset")
    return {"ok": True, "message": "If that account exists, a code has been sent."}


def reset(req):
    email, password = email_of(req.body), password_of(req.body)
    rate_limit(f"reset:{email}", 10, 3600)
    with db.transaction() as tx:
        u = tx.one("SELECT id, status FROM users WHERE email=%s", email)
    if not u or not _use_code(u["id"], "reset", str(req.body.get("code", ""))):
        raise ApiError(422, "bad_code", "The code is wrong or expired")
    with db.transaction() as tx:
        tx.all("UPDATE users SET password_hash=%s, email_verified=TRUE WHERE id=%s", hash_password(password), u["id"])
        tx.all("UPDATE sessions SET revoked_at=now() WHERE kind='user' AND subject_id=%s", u["id"])
        # A blocked account keeps its Telegram link, so it cannot be replaced by a new one.
        if u["status"] == "active":
            telegram.unlink(tx, u["id"])
        audit(tx, "user", u["id"], "user.password_reset", u["id"], ip=req.ip)
    return {"ok": True}


def verify_email(req):
    email = email_of(req.body)
    rate_limit(f"verify:{email}", 10, 3600)
    with db.transaction() as tx:
        u = tx.one("SELECT id, email_verified FROM users WHERE email=%s", email)
    if not u or u["email_verified"] or not _use_code(u["id"], "verify", str(req.body.get("code", ""))):
        raise ApiError(422, "bad_code", "The code is wrong or expired")
    with db.transaction() as tx:
        tx.all("UPDATE users SET email_verified=TRUE WHERE id=%s", u["id"])
        twofa.record(tx, "user", u["id"], True, "password", req)
        return new_session(tx, req.cfg, "user", u["id"], req.ip, SESSION_DAYS)


def resend(req):
    email = email_of(req.body)
    rate_limit(f"resend:{email}", 3, 3600)
    with db.transaction() as tx:
        u = tx.one("SELECT id FROM users WHERE email=%s AND NOT email_verified", email)
    if u:
        _send_code(req, u["id"], email, "verify")
    return {"ok": True}


ROUTES = [route(f"/api/v1/auth/{p}", "POST", h) for p, h in [
    ("register", register), ("login", login), ("refresh", refresh), ("logout", logout), ("forgot-password", forgot),
    ("reset-password", reset), ("verify-email", verify_email), ("resend-verification", resend)]]
