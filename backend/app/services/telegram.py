"""Telegram Bot API, Mini App initData verification and bot commands."""
import hashlib
import hmac
import json
import logging
import time
from urllib.parse import parse_qsl

import httpx2

from ..core import ApiError
from ..database import db

log = logging.getLogger("aurevan.telegram")
transport = None  # tests set an httpx2.MockTransport here
MAX_AGE = 24 * 3600


def configured(cfg):
    return bool(cfg.telegram_token)


def webapp_url(cfg):
    return (cfg.telegram_url or cfg.public_url).rstrip("/")


def webhook_secret(cfg):
    """Derived, so no extra variable is needed. Telegram echoes it in a header."""
    return hmac.new(cfg.jwt_secret.encode(), b"telegram-webhook", hashlib.sha256).hexdigest()


def verify_init_data(cfg, init_data):
    """https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app"""
    if not configured(cfg):
        raise ApiError(503, "unavailable", "Telegram sign-in is not set up")
    bad = ApiError(401, "bad_telegram_data", "Telegram data could not be verified. Reopen the app from the bot.")
    try:
        pairs = parse_qsl(str(init_data or "")[:8192], keep_blank_values=True, strict_parsing=True)
        data = dict(pairs)
        if len(data) != len(pairs):
            raise bad
        received = data.pop("hash")
        check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        key = hmac.new(b"WebAppData", cfg.telegram_token.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(hmac.new(key, check.encode(), hashlib.sha256).hexdigest().encode(), received.encode()):
            raise bad
        age = time.time() - int(data["auth_date"])
        user = json.loads(data["user"])
        if not -300 <= age <= MAX_AGE or not isinstance(user.get("id"), int) or user.get("is_bot"):
            raise bad
    except (KeyError, ValueError, TypeError, AttributeError):
        raise bad
    return user


def profile_photo(cfg, telegram_id):
    """The linked account's current Telegram photo as bytes, or None. The bot token stays here."""
    base = f"https://api.telegram.org/bot{cfg.telegram_token}"
    try:
        with httpx2.Client(timeout=10, transport=transport) as client:
            photos = client.post(f"{base}/getUserProfilePhotos", json={"user_id": telegram_id, "limit": 1}).json()["result"]["photos"]
            if not photos:
                return None
            file_id = photos[0][0]["file_id"]  # the smallest size is enough for an avatar
            path = client.post(f"{base}/getFile", json={"file_id": file_id}).json()["result"]["file_path"]
            r = client.get(f"https://api.telegram.org/file/bot{cfg.telegram_token}/{path}")
        return r.content if r.status_code == 200 and len(r.content) <= 1_000_000 else None
    except Exception as exc:
        log.warning("telegram profile photo failed: %s", type(exc).__name__)  # never log the URL: it holds the token
        return None


def call(cfg, method, **payload):
    """Returns 'ok', 'gone' (the chat can no longer be written to) or 'retry'."""
    try:
        with httpx2.Client(timeout=15, transport=transport) as client:
            r = client.post(f"https://api.telegram.org/bot{cfg.telegram_token}/{method}", json=payload)
        if r.status_code == 200 and r.json().get("ok"):
            return "ok"
        if r.status_code == 403 or (r.status_code == 400 and "chat not found" in r.text):
            return "gone"
        log.warning("telegram %s rejected status=%s", method, r.status_code)
    except Exception as exc:
        # The URL contains the token, so only the exception type is logged.
        log.warning("telegram %s failed: %s", method, type(exc).__name__)
    return "retry"


def setup(cfg):
    """Registers the webhook, commands and menu button. Runs at every start."""
    url = webapp_url(cfg)
    if not configured(cfg) or not url.startswith("https://"):
        if configured(cfg):
            log.warning("telegram bot inactive: set TELEGRAM_WEBAPP_URL to your https address")
        return
    results = [
        call(cfg, "setWebhook", url=url + "/api/telegram/webhook", secret_token=webhook_secret(cfg), allowed_updates=["message"]),
        call(cfg, "setMyCommands", commands=[{"command": "start", "description": "Open AUREVAN SMM"},
                                             {"command": "help", "description": "How to use the app"}]),
        call(cfg, "setChatMenuButton", menu_button={"type": "web_app", "text": "Open app", "web_app": {"url": url + "/"}}),
    ]
    log.info("telegram setup: webhook=%s commands=%s menu=%s", *results)


def remember_chat(tx, user_id, telegram_id):
    """A linked chat is where this customer's notifications are sent."""
    tx.all("INSERT INTO device_tokens(user_id,token) VALUES (%s,%s) ON CONFLICT (token) DO UPDATE SET user_id=excluded.user_id, updated_at=now()",
           user_id, f"tg:{telegram_id}")


def unlink(tx, user_id):
    tx.all("DELETE FROM telegram_links WHERE user_id=%s", user_id)
    tx.all("DELETE FROM device_tokens WHERE user_id=%s", user_id)


def handle_update(cfg, update):
    message = update.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat") or {}
    text = message.get("text")
    if chat.get("type") != "private" or not isinstance(text, str) or not isinstance(chat.get("id"), int):
        return
    url = webapp_url(cfg) + "/"
    words = text.split()
    command = words[0].split("@")[0] if words else ""
    if command == "/start":
        with db.transaction() as tx:
            link = tx.one("SELECT user_id FROM telegram_links WHERE telegram_id=%s", chat["id"])
            if link:
                remember_chat(tx, link["user_id"], chat["id"])
        code = words[1][4:] if len(words) > 1 and words[1].startswith("ref_") else ""
        if code.isalnum() and len(code) <= 20:
            url += "?ref=" + code
        reply = "Welcome to AUREVAN SMM. Tap the button to open the app."
    else:
        reply = ("Commands:\n/start - open the app\n/help - this message\n\nIn the app you can add funds with USDT (BEP20), "
                 "place and track orders, and contact support. Link your account to get updates here.")
    call(cfg, "sendMessage", chat_id=chat["id"], text=reply,
         reply_markup={"inline_keyboard": [[{"text": "Open AUREVAN SMM", "web_app": {"url": url}}]]})
