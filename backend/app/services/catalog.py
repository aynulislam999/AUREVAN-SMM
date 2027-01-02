"""Service catalogue: synchronisation, pricing and the safe customer view."""
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from ..core import ApiError, money, money_up, setting
from ..database import db
from . import pricing, provider

# Order types whose request fields are confirmed by the provider documentation.
# The published API page lists only service, link, quantity, runs and interval for `add`,
# so types that need extra input (comments, usernames, answers, subscriptions) are not
# orderable. Add an entry here ONLY after the provider confirms the parameter names.
ORDER_FIELDS = {
    "default": [
        {"name": "link", "label": "Link or username", "type": "text", "required": True},
        {"name": "quantity", "label": "Quantity", "type": "number", "required": True},
    ],
}


def price_per_1000(s, default_markup):
    if s["price_override"] is not None:
        return s["price_override"]
    if s.get("selling_price") is not None:
        return s["selling_price"]
    cost = s["cost_per_1000"]
    if s["markup_percent"] is None and s["markup_fixed"] is None:
        return money_up(cost * (1 + Decimal(default_markup) / 100))
    return money_up(cost * (1 + (s["markup_percent"] or 0) / 100) + (s["markup_fixed"] or 0))


def limits(s):
    low = max(s["provider_min"], s["min_override"] or 0)
    high = min(s["provider_max"], s["max_override"] or s["provider_max"])
    return low, high


def order_fields(s):
    fields = list(ORDER_FIELDS.get(s["service_type"], []))
    if fields and s["drip_feed"]:
        fields += [{"name": "runs", "label": "Drip-feed runs (optional)", "type": "number", "required": False},
                   {"name": "interval", "label": "Minutes between runs (optional)", "type": "number", "required": False}]
    return fields


def public_view(s, default_markup, price=None):
    low, high = limits(s)
    return {"id": s["id"], "name": s["display_name"], "description": s["description"],
            "delivery_info": s["delivery_info"], "category_id": s["category_id"], "category": s.get("category"),
            "price_per_1000": price_per_1000(s, default_markup) if price is None else price, "min": low, "max": high,
            "refill": s["refill"], "cancel": s["cancel"], "fields": order_fields(s), "drip_feed": s["drip_feed"]}


# Order matters: the first match wins. The category is checked before the service name.
PLATFORMS = [
    ("telegram", "Telegram", r"telegram|\mtg\M"), ("facebook", "Facebook", r"facebook|\mfb\M"), ("instagram", "Instagram", r"instagram|\mig\M|insta"),
    ("youtube", "YouTube", r"youtube|\myt\M"), ("tiktok", "TikTok", r"tik ?tok"), ("twitter", "Twitter / X", r"twitter|\mtweet|\mx\M"),
    ("whatsapp", "WhatsApp", r"whats ?app"), ("spotify", "Spotify", r"spotify"), ("linkedin", "LinkedIn", r"linked ?in"),
    ("snapchat", "Snapchat", r"snapchat"), ("threads", "Threads", r"threads"), ("discord", "Discord", r"discord"),
    ("twitch", "Twitch", r"twitch"), ("website", "Website", r"website|traffic|\mseo\M"), ("other", "Other", None),
]


def _platform_case(column, otherwise):
    return "CASE " + " ".join(f"WHEN lower({column}) ~ '{rx}' THEN '{key}'" for key, _, rx in PLATFORMS if rx) + f" ELSE {otherwise} END"


PLATFORM_SQL = "(" + _platform_case("c.name", _platform_case("s.display_name", "'other'")) + ")"


def scrub(name, url):
    """Remove links and the integration host's own name from imported labels."""
    name = re.sub(r"(https?://|www\.)\S+|\b\S+\.(com|net|org|io|co)\b", "", str(name), flags=re.I)
    for part in (urlsplit(url).hostname or "").split("."):
        if len(part) > 3:
            name = re.sub(re.escape(part), "", name, flags=re.I)
    name = re.sub(r"\[\s*\]|\(\s*\)", "", name)  # brackets left empty by the removals above
    return re.sub(r"\s{2,}", " ", name).strip(" -|:")[:200]


def _repair(tx, service_id, raw_name, raw_category, url):
    """Earlier imports cut the brackets off the ends of labels. Restore only labels nobody has edited."""
    for raw, current, apply in (
        (raw_name, "SELECT display_name FROM services WHERE id=%s", "name"),
        (raw_category, "SELECT c.name FROM services s JOIN categories c ON c.id=s.category_id WHERE s.id=%s", "category")):
        fixed = scrub(raw, url)
        cut = fixed.strip(" -|:[]()")
        if not fixed or fixed == cut or tx.val(current, service_id) != cut:
            continue
        if apply == "name":
            tx.all("UPDATE services SET display_name=%s WHERE id=%s", fixed, service_id)
        else:
            tx.all("INSERT INTO categories(name,sort,active) SELECT %s, sort, active FROM categories WHERE name=%s "
                   "ON CONFLICT (name) DO NOTHING", fixed, cut)
            tx.all("UPDATE services SET category_id=(SELECT id FROM categories WHERE name=%s) WHERE id=%s", fixed, service_id)


AUTO_SYNC_HOURS = 6


def sync_if_due(cfg):
    """Background refresh of the service list. Selling prices are never changed by it."""
    if not (cfg.provider_url and cfg.provider_key):
        return None
    with db.transaction() as tx:
        recent = tx.one("SELECT 1 AS x FROM integration_events WHERE action='services' "
                        "AND created_at > now() - make_interval(hours => %s)", AUTO_SYNC_HOURS)
    return None if recent else sync(cfg)


def sync(cfg):
    try:
        balance = provider.call(cfg, "balance")
        items = provider.call(cfg, "services")
    except provider.ProviderError as e:
        raise ApiError(502, "integration", f"Synchronisation failed ({e.code})")
    currency = str(balance.get("currency", "")).upper() if isinstance(balance, dict) else ""
    url = provider.credentials(cfg)[0]
    if not isinstance(items, list):
        raise ApiError(502, "integration", "Synchronisation failed (bad_response)")
    with db.transaction() as tx:
        rate = Decimal(1)
        if currency != "USD":
            configured = setting(tx, "cost_to_usd_rate")
            if not configured:
                raise ApiError(409, "currency", "The integration account does not bill in USD. "
                               "Set 'cost_to_usd_rate' in Settings, then synchronise again.")
            rate = Decimal(configured)
        seen, added, skipped = [], 0, 0
        for item in items:
            try:
                ext = str(item["service"])
                kind = str(item["type"]).strip().lower().replace(" ", "_")
                cost = money(Decimal(str(item["rate"])) * rate)
                low, high = int(item["min"]), int(item["max"])
                if cost < 0 or not cost.is_finite() or low < 0 or high < max(low, 1) or high > 2_000_000_000:
                    raise ValueError
            except (KeyError, TypeError, ValueError, InvalidOperation):
                skipped += 1
                continue
            seen.append(ext)
            existing = tx.one("SELECT id FROM services WHERE external_id=%s", ext)
            if existing:
                # Admin-edited names, descriptions, pricing and limits are preserved.
                tx.all("UPDATE services SET cost_per_1000=%s, provider_min=%s, provider_max=%s, refill=%s, cancel=%s, "
                       "service_type=%s, provider_name=%s, provider_category=%s, available=TRUE, updated_at=now() WHERE id=%s",
                       cost, max(low, 1), high, bool(item.get("refill")), bool(item.get("cancel")), kind,
                       scrub(item.get("name", ""), url), scrub(item.get("category", ""), url), existing["id"])
                _repair(tx, existing["id"], item.get("name", ""), item.get("category", ""), url)
                continue
            category = scrub(item.get("category", ""), url) or "General"
            tx.all("INSERT INTO categories(name) VALUES (%s) ON CONFLICT (name) DO NOTHING", category)
            tx.all("INSERT INTO services(external_id,category_id,display_name,service_type,cost_per_1000,provider_min,provider_max,refill,cancel) "
                   "VALUES (%s,(SELECT id FROM categories WHERE name=%s),%s,%s,%s,%s,%s,%s,%s)",
                   ext, category, scrub(item.get("name", ""), url) or "Unnamed service", kind, cost, max(low, 1), high,
                   bool(item.get("refill")), bool(item.get("cancel")))
            tx.all("UPDATE services SET provider_name=%s, provider_category=%s WHERE external_id=%s",
                   scrub(item.get("name", ""), url), scrub(item.get("category", ""), url), ext)
            pricing.store(tx, tx.val("SELECT id FROM services WHERE external_id=%s", ext), None)
            added += 1
        # An empty list is far more likely a fault than a real empty catalogue.
        if seen:
            for row in tx.all("SELECT id, external_id FROM services WHERE available"):
                if row["external_id"] not in set(seen):
                    tx.all("UPDATE services SET available=FALSE WHERE id=%s", row["id"])
    return {"added": added, "received": len(seen), "skipped": skipped}
