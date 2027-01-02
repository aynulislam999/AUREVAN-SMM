"""Telegram Bot API, Mini App initData verification and bot commands."""
import hashlib
import hmac
import json
import logging
import time
from urllib.parse import parse_qsl

import httpx2

from ..core import ApiError, setting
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


def ask(cfg, method, **payload):
    """A Bot API method whose answer is needed. Returns its `result`, or None."""
    try:
        with httpx2.Client(timeout=8, transport=transport) as client:
            data = client.post(f"https://api.telegram.org/bot{cfg.telegram_token}/{method}", json=payload).json()
        return data["result"] if data.get("ok") else None
    except Exception as exc:
        log.warning("telegram %s failed: %s", method, type(exc).__name__)
        return None


_usernames = {}


def bot_username(cfg):
    if configured(cfg) and cfg.telegram_token not in _usernames:
        me = ask(cfg, "getMe")
        if isinstance(me, dict) and me.get("username"):
            _usernames[cfg.telegram_token] = me["username"]
    return _usernames.get(cfg.telegram_token, "")


def known_username(cfg):
    return _usernames.get(cfg.telegram_token, "")


def menu_button(cfg, gated):
    """The menu button would open the app without passing the join check, so it is hidden while one applies."""
    url = webapp_url(cfg)
    if configured(cfg) and url.startswith("https://"):
        button = {"type": "commands"} if gated else {"type": "web_app", "text": "Open app", "web_app": {"url": url + "/"}}
        call(cfg, "setChatMenuButton", menu_button=button)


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
        call(cfg, "setWebhook", url=url + "/api/telegram/webhook", secret_token=webhook_secret(cfg), allowed_updates=["message", "callback_query"]),
        call(cfg, "setMyCommands", commands=[{"command": "start", "description": "Open AUREVAN SMM"},
                                             {"command": "help", "description": "How to use the app"}]),
    ]
    with db.transaction() as tx:
        gated = tx.val("SELECT count(*) FROM force_join_chats WHERE active") > 0
    menu_button(cfg, gated)
    bot_username(cfg)
    log.info("telegram setup: webhook=%s commands=%s", *results)


def remember_chat(tx, user_id, telegram_id):
    """A linked chat is where this customer's notifications are sent."""
    tx.all("INSERT INTO device_tokens(user_id,token) VALUES (%s,%s) ON CONFLICT (token) DO UPDATE SET user_id=excluded.user_id, updated_at=now()",
           user_id, f"tg:{telegram_id}")


def unlink(tx, user_id):
    tx.all("DELETE FROM telegram_links WHERE user_id=%s", user_id)
    tx.all("DELETE FROM device_tokens WHERE user_id=%s", user_id)


def handle_update(cfg, update):
    callback = update.get("callback_query")
    if isinstance(callback, dict):
        return handle_joined(cfg, callback)
    message = update.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat") or {}
    text = message.get("text")
    if chat.get("type") != "private" or not isinstance(text, str) or not isinstance(chat.get("id"), int):
        return
    words = text.split()
    command = words[0].split("@")[0] if words else ""
    if command == "/start":
        with db.transaction() as tx:
            link = tx.one("SELECT user_id FROM telegram_links WHERE telegram_id=%s", chat["id"])
            if link:
                remember_chat(tx, link["user_id"], chat["id"])
            welcome = setting(tx, "bot_welcome")
        code = words[1][4:] if len(words) > 1 and words[1].startswith("ref_") else ""
        send_start(cfg, chat["id"], welcome, code if code.isalnum() and len(code) <= 20 else "")
    else:
        call(cfg, "sendMessage", chat_id=chat["id"], text=(
            "Commands:\n/start - open the app\n/help - this message\n\nIn the app you can add funds with USDT (BEP20), "
            "place and track orders, and contact support. Link your account to get updates here."))


def send_start(cfg, chat_id, welcome, code):
    """The app button, or first the chats that must be joined."""
    from . import gate
    missing = gate.missing(cfg, chat_id, fresh=True)
    if missing:
        text = welcome + "\n\nTo continue, join the channels and groups below, then tap \"I have joined\"."
        keys = [[{"text": "Join " + c["title"], "url": c["url"]}] for c in missing]
        keys.append([{"text": "I have joined", "callback_data": "joined:" + code}])
    else:
        text = welcome + "\n\nTap the button to open the app."
        url = webapp_url(cfg) + "/" + ("?ref=" + code if code else "")
        keys = [[{"text": "Open AUREVAN SMM", "web_app": {"url": url}}]]
    call(cfg, "sendMessage", chat_id=chat_id, text=text, reply_markup={"inline_keyboard": keys})


def handle_joined(cfg, callback):
    from . import gate
    data, sender = str(callback.get("data") or ""), (callback.get("from") or {}).get("id")
    if not data.startswith("joined:") or not isinstance(sender, int):
        return
    left = gate.missing(cfg, sender, fresh=True)
    call(cfg, "answerCallbackQuery", callback_query_id=str(callback.get("id")), show_alert=bool(left),
         text="Please join all of them first: " + ", ".join(c["title"] for c in left)[:150] if left else "Thank you")
    if not left:
        with db.transaction() as tx:
            welcome = setting(tx, "bot_welcome")
        code = data[7:]
        send_start(cfg, sender, welcome, code if code.isalnum() and len(code) <= 20 else "")
