"""Force join: Telegram-made accounts must stay in the chats the admin lists.

Nothing here is called while a database transaction is open, except plain reads of its own.
"""
import logging
import time

from ..core import ApiError
from ..database import db
from . import telegram

log = logging.getLogger("aurevan.gate")
_cache = {}  # (token, chat, telegram id) -> (is member, checked at)


def _chats():
    with db.transaction() as tx:
        return tx.all("SELECT chat, title, url FROM force_join_chats WHERE active ORDER BY id")


def is_member(cfg, chat, telegram_id, fresh=False):
    key, now = (cfg.telegram_token, chat, telegram_id), time.monotonic()
    hit = _cache.get(key)
    if hit and not fresh and now - hit[1] < (60 if hit[0] else 5):
        return hit[0]
    result = telegram.ask(cfg, "getChatMember", chat_id=chat, user_id=telegram_id)
    if not isinstance(result, dict):
        # Telegram unreachable, or the bot lost its admin rights: never lock every customer out over that.
        log.warning("membership could not be checked for %s", chat)
        return True
    status = result.get("status")
    member = status in ("creator", "administrator", "member") or (status == "restricted" and result.get("is_member") is True)
    if len(_cache) > 20000:
        _cache.clear()
    _cache[key] = (member, now)
    return member


def missing(cfg, telegram_id, fresh=False):
    if not telegram.configured(cfg):
        return []
    return [{"title": c["title"], "url": c["url"]} for c in _chats() if not is_member(cfg, c["chat"], telegram_id, fresh)]


def missing_for_user(cfg, user_id, fresh=False):
    with db.transaction() as tx:
        tg = tx.val("SELECT telegram_signup_id FROM users WHERE id=%s", user_id)
    return [] if tg is None else missing(cfg, tg, fresh)


def require(cfg, user_id):
    if missing_for_user(cfg, user_id):
        raise ApiError(403, "join_required", "Join our channels to continue")


def inspect(cfg, chat, link):
    """Admin adds a chat: the bot must be an administrator there, or membership cannot be read."""
    if not telegram.configured(cfg):
        raise ApiError(409, "unavailable", "Set TELEGRAM_BOT_TOKEN first")
    info = telegram.ask(cfg, "getChat", chat_id=chat)
    me = telegram.ask(cfg, "getMe")
    if not isinstance(info, dict) or not isinstance(me, dict):
        raise ApiError(422, "invalid", "Telegram could not find that chat. Use @username, or the -100… ID for a private chat.")
    own = telegram.ask(cfg, "getChatMember", chat_id=chat, user_id=me.get("id"))
    if not isinstance(own, dict) or own.get("status") not in ("administrator", "creator"):
        raise ApiError(422, "invalid", "Add the bot to that channel or group as an administrator first")
    url = link or (f"https://t.me/{info['username']}" if info.get("username") else info.get("invite_link") or "")
    if not url.startswith("https://t.me/"):
        raise ApiError(422, "invalid", "This chat is private: paste its invite link (https://t.me/+…)")
    return str(info.get("title") or chat)[:100], url


def changed(cfg):
    _cache.clear()
    telegram.menu_button(cfg, bool(_chats()))
