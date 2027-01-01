"""Selling prices. Priority: individual price, then pricing group, then the default selling price.

The default selling price is stored on the service. It changes only when an administrator edits
pricing or asks for recalculation, never because the provider's cost changed.
"""
from decimal import Decimal

from ..core import money_up, setting


def formula(tx, s):
    """What the markup rules give today: service markup, else category markup, else global."""
    if s["price_override"] is not None:
        return s["price_override"]
    cost = s["cost_per_1000"]
    if s["markup_percent"] is not None or s["markup_fixed"] is not None:
        return money_up(cost * (1 + (s["markup_percent"] or 0) / 100) + (s["markup_fixed"] or 0))
    percent = tx.val("SELECT markup_percent FROM categories WHERE id=%s", s["category_id"])
    if percent is None:
        percent = Decimal(setting(tx, "default_markup_percent"))
    return money_up(cost * (1 + percent / 100))


def default_price(tx, s):
    if s["price_override"] is not None:
        return s["price_override"]
    return s["selling_price"] if s["selling_price"] is not None else formula(tx, s)


def record(tx, scope, subject_id, service_id, old, new, admin_id):
    if old != new:
        tx.all("INSERT INTO price_history(scope,subject_id,service_id,old_price,new_price,admin_id) VALUES (%s,%s,%s,%s,%s,%s)",
               scope, subject_id, service_id, old, new, admin_id)


def store(tx, service_id, admin_id):
    """Recalculate one service's stored price from the rules."""
    s = tx.one("SELECT * FROM services WHERE id=%s FOR UPDATE", service_id)
    new = formula(tx, s)
    record(tx, "default", None, service_id, s["selling_price"], new, admin_id)
    tx.all("UPDATE services SET selling_price=%s WHERE id=%s", new, service_id)
    return new


class Book:
    """One customer's or reseller's prices, loaded once."""

    def __init__(self, tx, user_id=None, reseller=None):
        self.tx, self.reseller = tx, reseller
        self.own, self.group, self.discount = {}, {}, Decimal(0)
        if reseller:
            group_id = reseller["pricing_group_id"]
            rows = tx.all("SELECT service_id, price_per_1000 AS price FROM reseller_prices WHERE reseller_id=%s", reseller["id"])
        else:
            group_id = tx.val("SELECT pricing_group_id FROM users WHERE id=%s", user_id)
            rows = tx.all("SELECT service_id, price FROM user_prices WHERE user_id=%s", user_id)
        self.own = {r["service_id"]: r["price"] for r in rows}
        if group_id:
            self.group = {r["service_id"]: r["price"] for r in tx.all("SELECT service_id, price FROM group_prices WHERE group_id=%s", group_id)}
            self.discount = tx.val("SELECT discount_percent FROM pricing_groups WHERE id=%s", group_id) or Decimal(0)

    def price(self, s):
        if s["id"] in self.own:
            return self.own[s["id"]]
        if self.reseller and self.reseller["markup_percent"] is not None:
            # An individual reseller markup is an individual rule, so it outranks the group.
            return money_up(s["cost_per_1000"] * (1 + self.reseller["markup_percent"] / 100))
        if s["id"] in self.group:
            return self.group[s["id"]]
        base = default_price(self.tx, s)
        return money_up(base * (1 - self.discount / 100)) if self.discount else base
