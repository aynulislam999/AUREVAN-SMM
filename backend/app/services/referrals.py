"""Who invited whom, whether the two look like the same person, and what the inviter earns."""
from decimal import Decimal

from ..core import money, notify, setting, sha
from . import wallet


def remember_device(tx, user_id, device):
    """`device` is a random value the app keeps in this browser; only its hash is stored."""
    device = str(device or "")[:100]
    if device:
        tx.all("INSERT INTO user_devices(user_id,device_hash) VALUES (%s,%s) ON CONFLICT DO NOTHING", user_id, sha(device))


def attach(tx, referrer_id, user_id, device, ip, same_email=False):
    """Records the invitation. Only a 'unique' friend earns the inviter anything."""
    device = str(device or "")[:100]
    tag, flag = "unique", None
    if same_email:
        tag, flag = "same_email", "Same mailbox as referrer"
    elif device and tx.one("SELECT 1 AS x FROM user_devices WHERE user_id=%s AND device_hash=%s", referrer_id, sha(device)):
        tag, flag = "same_device", "Same device as referrer"
    elif tx.one("SELECT 1 AS x FROM users WHERE id=%s AND signup_ip=%s", referrer_id, ip) or tx.one(
            "SELECT 1 AS x FROM login_events WHERE kind='user' AND subject_id=%s AND ip=%s AND ok", referrer_id, ip):
        tag, flag = "same_ip", "Same IP address as referrer"
    tx.all("INSERT INTO referrals(referee_id,referrer_id,blocked,flag,tag) VALUES (%s,%s,%s,%s,%s)",
           user_id, referrer_id, tag != "unique", flag, tag)


def on_spend(tx, user_id, amount, source):
    """Called once for each completed purchase (`source` makes a repeat harmless)."""
    if user_id is None or not setting(tx, "referral_enabled") or amount <= 0:
        return
    r = tx.one("SELECT * FROM referrals WHERE referee_id=%s AND NOT blocked", user_id)
    if not r:
        return
    percent = Decimal(setting(tx, "referral_percent"))
    # Lock the referrer's wallet first so a limit cannot be raced.
    tx.one("SELECT 1 AS x FROM wallets WHERE user_id=%s FOR UPDATE", r["referrer_id"])
    if tx.val("SELECT status FROM users WHERE id=%s", r["referrer_id"]) != "active":
        return
    if percent > 0:
        reward = money(amount * percent / 100)
    else:
        # Older rule: one fixed reward for a friend's first qualifying order.
        if amount < Decimal(setting(tx, "referral_min_order")):
            return
        if tx.one("SELECT 1 AS x FROM referral_rewards WHERE referee_id=%s", user_id):
            return
        if tx.val("SELECT count(*) FROM referral_rewards WHERE referrer_id=%s", r["referrer_id"]) >= int(setting(tx, "referral_max_rewards")):
            return
        reward, source = money(Decimal(setting(tx, "referral_reward"))), f"first:{user_id}"
    if reward <= 0:
        return
    added = tx.one("INSERT INTO referral_rewards(referee_id,referrer_id,amount,source) VALUES (%s,%s,%s,%s) "
                   "ON CONFLICT (source) DO NOTHING RETURNING id", user_id, r["referrer_id"], reward, source)
    if added:
        wallet.post(tx, r["referrer_id"], reward, "referral_reward", f"referral:{source}", "Referral reward")
        shown = f"{reward:f}".rstrip("0").rstrip(".")
        notify(tx, r["referrer_id"], "referral", "Referral reward", f"You earned ${shown}.")
