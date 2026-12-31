"""Promo codes, referral rewards and loyalty points."""
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

from ..core import ApiError, money, notify, now, setting
from . import wallet


def promo_discount(tx, user_id, code, subtotal, lock=False):
    p = tx.one("SELECT * FROM promo_codes WHERE code=%s" + (" FOR UPDATE" if lock else ""), code.strip().upper())
    if not p or not p["active"] or (p["user_id"] and p["user_id"] != user_id):
        raise ApiError(422, "promo_invalid", "This promo code is not valid")
    if p["expires_at"] and p["expires_at"] <= now():
        raise ApiError(422, "promo_expired", "This promo code has expired")
    used = tx.val("SELECT count(*) FROM promo_redemptions WHERE promo_id=%s AND NOT released", p["id"])
    mine = tx.val("SELECT count(*) FROM promo_redemptions WHERE promo_id=%s AND user_id=%s AND NOT released", p["id"], user_id)
    if mine >= p["per_user_limit"]:
        raise ApiError(422, "promo_used", "You have already used this promo code")
    if p["usage_limit"] is not None and used >= p["usage_limit"]:
        raise ApiError(422, "promo_exhausted", "This promo code has reached its usage limit")
    if subtotal < p["min_order"]:
        raise ApiError(422, "promo_minimum", f"Minimum order for this code is ${p['min_order']:.2f}")
    discount = p["value"] if p["kind"] == "fixed" else subtotal * p["value"] / 100
    if p["max_discount"] is not None:
        discount = min(discount, p["max_discount"])
    return p, money(min(discount, subtotal))


def on_order_completed(tx, order):
    """Called once per order when it first becomes Completed. Both rewards are idempotent."""
    _referral(tx, order)
    _earn(tx, order)


def _referral(tx, order):
    if not setting(tx, "referral_enabled"):
        return
    r = tx.one("SELECT * FROM referrals WHERE referee_id=%s AND NOT blocked", order["user_id"])
    if not r or order["charge"] - order["refunded"] < Decimal(setting(tx, "referral_min_order")):
        return
    amount = money(Decimal(setting(tx, "referral_reward")))
    if amount <= 0:
        return
    # Lock the referrer's wallet first so the cap cannot be raced.
    tx.one("SELECT 1 AS x FROM wallets WHERE user_id=%s FOR UPDATE", r["referrer_id"])
    if tx.val("SELECT count(*) FROM referral_rewards WHERE referrer_id=%s", r["referrer_id"]) >= int(setting(tx, "referral_max_rewards")):
        return
    if tx.val("SELECT status FROM users WHERE id=%s", r["referrer_id"]) != "active":
        return
    added = tx.one("INSERT INTO referral_rewards(referee_id,referrer_id,amount) VALUES (%s,%s,%s) "
                   "ON CONFLICT (referee_id) DO NOTHING RETURNING id", r["referee_id"], r["referrer_id"], amount)
    if added:
        wallet.post(tx, r["referrer_id"], amount, "referral_reward", f"referral:{r['referee_id']}", "Referral reward")
        notify(tx, r["referrer_id"], "referral", "Referral reward", f"You earned ${amount:.2f}.")


def _earn(tx, order):
    if not setting(tx, "loyalty_enabled"):
        return
    net = order["charge"] - order["refunded"]
    points = int((net * Decimal(setting(tx, "loyalty_points_per_usd"))).to_integral_value(ROUND_DOWN))
    if points <= 0:
        return
    days = int(setting(tx, "loyalty_expiry_days"))
    added = tx.one(
        "INSERT INTO loyalty_transactions(user_id,points,remaining,description,reference,expires_at) VALUES (%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (reference) DO NOTHING RETURNING id",
        order["user_id"], points, points, f"Order #{order['id']}", f"order:{order['id']}",
        now() + timedelta(days=days) if days > 0 else None)
    if added:
        tx.all("UPDATE loyalty_accounts SET points=points+%s, lifetime_points=lifetime_points+%s WHERE user_id=%s",
               points, points, order["user_id"])


def expire_points(tx, user_id):
    tx.one("SELECT 1 AS x FROM loyalty_accounts WHERE user_id=%s FOR UPDATE", user_id)
    for lot in tx.all("SELECT * FROM loyalty_transactions WHERE user_id=%s AND remaining>0 AND expires_at<=now() FOR UPDATE", user_id):
        tx.all("UPDATE loyalty_transactions SET remaining=0 WHERE id=%s", lot["id"])
        tx.all("INSERT INTO loyalty_transactions(user_id,points,description,reference) VALUES (%s,%s,'Points expired',%s)",
               user_id, -lot["remaining"], f"expire:{lot['id']}")
        tx.all("UPDATE loyalty_accounts SET points=points-%s WHERE user_id=%s", lot["remaining"], user_id)


def redeem(tx, user_id, points, request_id):
    expire_points(tx, user_id)
    if not setting(tx, "loyalty_enabled"):
        raise ApiError(409, "disabled", "Rewards are not available")
    ref = f"redeem:{user_id}:{request_id}"
    if tx.one("SELECT 1 AS x FROM loyalty_transactions WHERE reference=%s", ref):
        return
    if points < int(setting(tx, "loyalty_min_redeem")):
        raise ApiError(422, "invalid", f"Minimum redemption is {setting(tx, 'loyalty_min_redeem')} points")
    today = tx.val("SELECT COALESCE(SUM(-points),0) FROM loyalty_transactions WHERE user_id=%s AND starts_with(reference,'redeem:') "
                   "AND created_at > now() - interval '1 day'", user_id)
    if today + points > int(setting(tx, "loyalty_daily_redeem_limit")):
        raise ApiError(422, "limit", "Daily redemption limit reached")
    if tx.val("SELECT points FROM loyalty_accounts WHERE user_id=%s", user_id) < points:
        raise ApiError(402, "insufficient_points", "Not enough points")
    left = points
    for lot in tx.all("SELECT * FROM loyalty_transactions WHERE user_id=%s AND remaining>0 ORDER BY expires_at NULLS LAST, id", user_id):
        take = min(left, lot["remaining"])
        tx.all("UPDATE loyalty_transactions SET remaining=remaining-%s WHERE id=%s", take, lot["id"])
        left -= take
        if left == 0:
            break
    tx.all("INSERT INTO loyalty_transactions(user_id,points,description,reference) VALUES (%s,%s,'Redeemed to wallet',%s)",
           user_id, -points, ref)
    tx.all("UPDATE loyalty_accounts SET points=points-%s WHERE user_id=%s", points, user_id)
    value = money(Decimal(points) / Decimal(int(setting(tx, "loyalty_points_per_usd_redeem"))))
    wallet.post(tx, user_id, value, "loyalty_redemption", ref, f"Redeemed {points} points")
