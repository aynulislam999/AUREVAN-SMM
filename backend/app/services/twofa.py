"""Authenticator-app codes (TOTP, RFC 6238) with one-time recovery codes."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from reportlab.graphics.barcode import qrencoder

from ..core import ApiError, _fernet, rate_limit, sha


TABLES = {"user": "users", "admin": "admins"}


def code_at(secret, step):
    key = base64.b32decode(secret)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


def _match(secret, code, after):
    """The time step the code belongs to. Each step is accepted once."""
    current = int(time.time() // 30)
    for step in (current - 1, current, current + 1):
        if step > after and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def _secret(cfg, row):
    return _fernet(cfg).decrypt(row["totp_secret"].encode()).decode()


def require(tx, cfg, kind, row, code, ip):
    """Call after the first factor has been proven. Does nothing when 2FA is off."""
    if not row["totp_enabled"]:
        return
    code = str(code or "").replace(" ", "").replace("-", "").upper()[:20]
    if not code:
        raise ApiError(403, "otp_required", "Enter the code from your authenticator app")
    rate_limit(f"otp:{kind}:{row['id']}", 8, 900)
    step = _match(_secret(cfg, row), code, row["totp_step"]) if len(code) == 6 and code.isdigit() else None
    if step:
        tx.all(f"UPDATE {TABLES[kind]} SET totp_step=%s WHERE id=%s", step, row["id"])
        return
    if tx.all("DELETE FROM recovery_codes WHERE kind=%s AND subject_id=%s AND code_hash=%s RETURNING kind",
              kind, row["id"], sha(code)):
        return
    raise ApiError(403, "bad_otp", "That code is wrong or already used")


def begin(tx, cfg, kind, row):
    if row["totp_enabled"]:
        raise ApiError(409, "enabled", "Two-step sign-in is already on")
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    tx.all(f"UPDATE {TABLES[kind]} SET totp_secret=%s, totp_step=0 WHERE id=%s",
           _fernet(cfg).encrypt(secret.encode()).decode(), row["id"])
    uri = f"otpauth://totp/{quote('AUREVAN SMM:' + row['email'])}?secret={secret}&issuer=AUREVAN%20SMM"
    qr = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    qr.addData(uri)
    qr.make()
    n = qr.getModuleCount()
    return {"secret": secret, "uri": uri, "rows": ["".join("1" if qr.isDark(r, c) else "0" for c in range(n)) for r in range(n)]}


def enable(tx, cfg, kind, row, code):
    if row["totp_enabled"] or not row["totp_secret"]:
        raise ApiError(409, "setup", "Start the setup again")
    rate_limit(f"otp:{kind}:{row['id']}", 8, 900)
    step = _match(_secret(cfg, row), str(code or "").strip()[:10], 0)
    if not step:
        raise ApiError(422, "bad_otp", "That code is wrong. Check your phone's clock and try again.")
    tx.all(f"UPDATE {TABLES[kind]} SET totp_enabled=TRUE, totp_step=%s WHERE id=%s", step, row["id"])
    codes = [secrets.token_hex(5).upper() for _ in range(8)]
    tx.all("DELETE FROM recovery_codes WHERE kind=%s AND subject_id=%s", kind, row["id"])
    for c in codes:
        tx.all("INSERT INTO recovery_codes(kind,subject_id,code_hash) VALUES (%s,%s,%s)", kind, row["id"], sha(c))
    return {"recovery_codes": codes}


def remove(tx, kind, subject_id):
    tx.all(f"UPDATE {TABLES[kind]} SET totp_enabled=FALSE, totp_secret=NULL, totp_step=0 WHERE id=%s", subject_id)
    tx.all("DELETE FROM recovery_codes WHERE kind=%s AND subject_id=%s", kind, subject_id)


def record(tx, kind, subject_id, ok, method, req):
    tx.all("INSERT INTO login_events(kind,subject_id,ok,method,ip,agent) VALUES (%s,%s,%s,%s,%s,%s)",
           kind, subject_id, ok, method, req.ip, str(req.headers.get("user-agent", ""))[:200])
