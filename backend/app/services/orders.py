"""Order placement, status synchronisation, refunds, refill and cancellation.

Network calls are never made while a database transaction is open.
"""
import json
import re
from decimal import ROUND_DOWN, Decimal

from ..core import ApiError, audit, integer, money, money_up, notify_user, setting, sha, text
from ..database import db
from . import catalog, provider, rewards, wallet

FINAL = ("Completed", "Partial", "Canceled", "Failed")
EXTERNAL_STATUS = {"pending": "Pending", "processing": "Processing", "in progress": "In Progress",
                   "inprogress": "In Progress", "completed": "Completed", "partial": "Partial",
                   "canceled": "Canceled", "cancelled": "Canceled"}
CUSTOMER_COLUMNS = ("id, service_id, service_name, target, quantity, charge, discount, refunded, status, "
                    "start_count, remains, cancel_status, created_at")


def reseller_price(tx, reseller, s):
    fixed = tx.val("SELECT price_per_1000 FROM reseller_prices WHERE reseller_id=%s AND service_id=%s", reseller["id"], s["id"])
    if fixed is not None:
        return fixed
    if reseller["markup_percent"] is not None:
        return money_up(s["cost_per_1000"] * (1 + reseller["markup_percent"] / 100))
    return catalog.price_per_1000(s, setting(tx, "default_markup_percent"))


def quote(tx, user_id, body, lock=False, reseller=None):
    s = tx.one("SELECT s.* FROM services s JOIN categories c ON c.id=s.category_id "
               "WHERE s.id=%s AND s.enabled AND s.available AND c.active", integer(body.get("service_id"), "service_id", 1))
    if not s:
        raise ApiError(404, "not_found", "This service is not available")
    if s["service_type"] not in catalog.ORDER_FIELDS:
        raise ApiError(409, "unsupported", "This service cannot be ordered yet")
    link = text(body, "link", 2, 500)
    if re.search(r"\s", link):
        raise ApiError(422, "invalid", "Link or username cannot contain spaces")
    low, high = catalog.limits(s)
    quantity = integer(body.get("quantity"), "Quantity", low, high)
    runs = interval = None
    if body.get("runs") not in (None, "") or body.get("interval") not in (None, ""):
        if not s["drip_feed"]:
            raise ApiError(422, "invalid", "Drip-feed is not available for this service")
        runs = integer(body.get("runs"), "Runs", 2, 100)
        interval = integer(body.get("interval"), "Interval", 1, 10080)
        # `quantity` is per run; the customer pays for, and receives, quantity x runs.
        if quantity * runs > high:
            raise ApiError(422, "invalid", f"Quantity x runs cannot exceed {high}")
        quantity *= runs
    price = reseller_price(tx, reseller, s) if reseller else catalog.price_per_1000(s, setting(tx, "default_markup_percent"))
    subtotal = money_up(price * quantity / 1000)
    promo, discount = None, Decimal(0)
    if body.get("promo_code"):
        promo, discount = rewards.promo_discount(tx, user_id, text(body, "promo_code", 2, 40), subtotal, lock)
    return {"service": s, "link": link, "quantity": quantity, "runs": runs, "interval": interval, "subtotal": subtotal, "promo": promo,
            "discount": discount, "total": subtotal - discount,
            "cost": money(s["cost_per_1000"] * quantity / 1000)}


def history(tx, order_id, status, source, note=None):
    tx.all("INSERT INTO order_status_history(order_id,status,source,note) VALUES (%s,%s,%s,%s)", order_id, status, source, note)


def place(cfg, user_id, body, key, reseller=None):
    """Exactly one of user_id / reseller is given. Customers get the order view; resellers the order id."""
    if not key or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", key):
        raise ApiError(422, "invalid", "Idempotency-Key header is required")
    fields = [body.get(k) for k in ("service_id", "link", "quantity", "promo_code")]
    if body.get("runs") or body.get("interval"):
        fields += [body.get("runs"), body.get("interval")]
    request_hash = sha(json.dumps(fields, default=str))
    rid = reseller["id"] if reseller else None
    owner_col, owner = ("reseller_id", rid) if reseller else ("user_id", user_id)
    with db.transaction() as tx:
        # The wallet lock serialises all of one owner's submissions.
        table = "reseller_wallets" if reseller else "wallets"
        w = tx.one(f"SELECT balance FROM {table} WHERE {owner_col}=%s FOR UPDATE", owner)
        old = tx.one(f"SELECT id, request_hash FROM orders WHERE {owner_col}=%s AND idempotency_key=%s", owner, key)
        if old:
            if old["request_hash"] != request_hash:
                raise ApiError(409, "duplicate", "This request key was already used for a different order")
            return {"id": old["id"]} if reseller else view(tx, old["id"], user_id)
        if not reseller and not tx.val("SELECT can_order FROM users WHERE id=%s", user_id):
            raise ApiError(403, "restricted", "Ordering is restricted on this account")
        q = quote(tx, user_id, body, lock=True, reseller=reseller)
        if w["balance"] < q["total"]:
            raise ApiError(402, "insufficient_funds", "Insufficient wallet balance")
        if reseller:
            today = tx.one("SELECT count(*) AS n, COALESCE(SUM(charge-refunded),0) AS spent FROM orders "
                           "WHERE reseller_id=%s AND created_at > now() - interval '1 day'", rid)
            if reseller["daily_order_limit"] is not None and today["n"] >= reseller["daily_order_limit"]:
                raise ApiError(429, "usage_limit", "Daily order limit reached")
            if reseller["daily_spend_limit"] is not None and today["spent"] + q["total"] > reseller["daily_spend_limit"]:
                raise ApiError(429, "usage_limit", "Daily spending limit reached")
        s = q["service"]
        oid = tx.val(
            "INSERT INTO orders(user_id,reseller_id,service_id,service_name,target,quantity,runs,interval_minutes,charge,discount,cost,status,submit_state,idempotency_key,request_hash) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'Pending','submitting',%s,%s) RETURNING id",
            None if reseller else user_id, rid, s["id"], s["display_name"], q["link"], q["quantity"], q["runs"], q["interval"],
            q["total"], q["discount"], q["cost"], key, request_hash)
        row = {"user_id": user_id, "reseller_id": rid}
        wallet.post_owner(tx, row, -q["total"], "order_payment", f"order:{oid}", f"Order #{oid}")
        if q["promo"]:
            tx.all("INSERT INTO promo_redemptions(promo_id,user_id,order_id,discount) VALUES (%s,%s,%s,%s)",
                   q["promo"]["id"], user_id, oid, q["discount"])
        history(tx, oid, "Pending", "reseller" if reseller else "customer")
        external_service, link, quantity = s["external_id"], q["link"], q["quantity"]
        extra = {}
        if q["runs"]:
            quantity //= q["runs"]
            extra = {"runs": q["runs"], "interval": q["interval"]}

    # The order and payment are committed before anything leaves this server.
    external_id, outcome = None, "accepted"
    try:
        result = provider.call(cfg, "add", service=external_service, link=link, quantity=quantity, **extra)
        external_id = result.get("order") if isinstance(result, dict) else None
        if external_id is None:
            outcome = "unknown"
    except provider.ProviderError as e:
        outcome = "unknown" if e.kind == "unknown" else "rejected"
    except Exception:
        outcome = "unknown"

    with db.transaction() as tx:
        o = tx.one("SELECT * FROM orders WHERE id=%s FOR UPDATE", oid)
        if outcome == "accepted":
            tx.all("UPDATE orders SET external_id=%s, submit_state='accepted', status='Processing', refill_eligible=FALSE, "
                   "cancel_eligible=(SELECT cancel FROM services WHERE id=orders.service_id), sync_problem=NULL WHERE id=%s",
                   str(external_id), oid)
            history(tx, oid, "Processing", "system")
        elif outcome == "rejected":
            tx.all("UPDATE orders SET submit_state='rejected', status='Failed' WHERE id=%s", oid)
            history(tx, oid, "Failed", "system")
            refund(tx, o, o["charge"], "Order could not be placed")
        else:
            tx.all("UPDATE orders SET submit_state='unknown', sync_problem='Submission result unknown; reconcile before any action' WHERE id=%s", oid)
            history(tx, oid, "Pending", "system", "Awaiting confirmation")
        if outcome != "rejected":
            notify_user(tx, o["user_id"], "order", f"Order #{oid} submitted", o["service_name"])
        return {"id": oid} if reseller else view(tx, oid, user_id)


def refund(tx, order, total_due, reason):
    """Bring the refunded amount up to `total_due` (never above the charge)."""
    o = tx.one("SELECT charge, refunded, user_id, reseller_id FROM orders WHERE id=%s FOR UPDATE", order["id"])
    due = min(money(total_due), o["charge"]) - o["refunded"]
    if due <= 0:
        return
    wallet.post_owner(tx, o, due, "refund", f"refund:{order['id']}:{o['refunded'] + due}", f"Refund for order #{order['id']}: {reason}")
    tx.all("UPDATE orders SET refunded=refunded+%s WHERE id=%s", due, order["id"])
    tx.all("UPDATE promo_redemptions SET released=TRUE WHERE order_id=%s AND (SELECT refunded=charge FROM orders WHERE id=%s)",
           order["id"], order["id"])
    notify_user(tx, o["user_id"], "order", "Refund issued", f"${due:.2f} returned for order #{order['id']}.")


def set_status(tx, order_id, status, source, remains=None, start_count=None, note=None):
    o = tx.one("SELECT * FROM orders WHERE id=%s FOR UPDATE", order_id)
    if remains is None:
        remains = o["remains"]
    tx.all("UPDATE orders SET remains=%s, start_count=COALESCE(%s,start_count), synced_at=now() WHERE id=%s",
           remains, start_count, order_id)
    if o["status"] == status or o["status"] in FINAL:
        return
    refill_ok = status == "Completed" and tx.val("SELECT refill FROM services WHERE id=%s", o["service_id"])
    tx.all("UPDATE orders SET status=%s, refill_eligible=%s, cancel_eligible=(cancel_eligible AND %s), sync_problem=NULL WHERE id=%s",
           status, refill_ok, status not in FINAL, order_id)
    history(tx, order_id, status, source, note)
    notify_user(tx, o["user_id"], "order", f"Order #{order_id}: {status}", o["service_name"])
    if status in ("Canceled", "Failed"):
        refund(tx, o, o["charge"], status)
    elif status == "Partial":
        if remains is None:
            tx.all("UPDATE orders SET sync_problem='Partial without remaining count; review refund' WHERE id=%s", order_id)
        else:
            left = max(0, min(remains, o["quantity"]))
            refund(tx, o, (o["charge"] * left / o["quantity"]).quantize(Decimal("0.000001"), ROUND_DOWN), "partial delivery")
    if status in ("Completed", "Partial") and o["user_id"] is not None:
        rewards.on_order_completed(tx, tx.one("SELECT * FROM orders WHERE id=%s", order_id))


def _int(v):
    try:
        return int(str(v).strip())
    except (ValueError, TypeError):
        return None


def sync_orders(cfg, order_ids=None):
    """Refresh up to 100 open orders (the documented batch limit)."""
    where = "submit_state='accepted' AND status IN ('Pending','Processing','In Progress')"
    with db.transaction() as tx:
        if order_ids is None:
            rows = tx.all(f"SELECT id, external_id FROM orders WHERE {where} ORDER BY synced_at NULLS FIRST LIMIT 100")
        else:
            rows = [r for i in order_ids[:100]
                    for r in tx.all(f"SELECT id, external_id FROM orders WHERE id=%s AND {where}", i)]
    if not rows:
        return 0
    try:
        data = provider.call(cfg, "status", orders=",".join(r["external_id"] for r in rows))
    except provider.ProviderError:
        return 0
    updated = 0
    for r in rows:
        item = data.get(r["external_id"]) if isinstance(data, dict) else None
        status = EXTERNAL_STATUS.get(str(item.get("status", "")).strip().lower()) if isinstance(item, dict) else None
        with db.transaction() as tx:
            if status is None:
                tx.all("UPDATE orders SET sync_problem='Status could not be read', synced_at=now() WHERE id=%s", r["id"])
                continue
            set_status(tx, r["id"], status, "sync", _int(item.get("remains")), _int(item.get("start_count")))
            updated += 1
    return updated


def sweep_stale(tx):
    """A crash between payment and the response leaves 'submitting'; treat as unknown."""
    tx.all("UPDATE orders SET submit_state='unknown', sync_problem='Submission interrupted; reconcile before any action' "
           "WHERE submit_state='submitting' AND created_at < now() - interval '5 minutes'")


def reconcile(cfg, admin_id, order_id, external_id, ip=None):
    """Resolve an unknown submission. With an external reference: attach it after checking
    that it exists. Without: the admin declares it was never placed, and it is refunded."""
    with db.transaction() as tx:
        o = tx.one("SELECT * FROM orders WHERE id=%s", order_id)
        if not o or o["submit_state"] != "unknown":
            raise ApiError(409, "not_needed", "This order does not need reconciliation")
    if external_id:
        try:
            data = provider.call(cfg, "status", order=external_id)
        except provider.ProviderError:
            raise ApiError(502, "integration", "That reference could not be verified")
        if not isinstance(data, dict) or "status" not in data:
            raise ApiError(502, "integration", "That reference could not be verified")
    with db.transaction() as tx:
        o = tx.one("SELECT * FROM orders WHERE id=%s FOR UPDATE", order_id)
        if o["submit_state"] != "unknown":
            raise ApiError(409, "not_needed", "Already reconciled")
        if external_id:
            if tx.one("SELECT 1 AS x FROM orders WHERE external_id=%s", external_id):
                raise ApiError(409, "duplicate", "That reference belongs to another order")
            tx.all("UPDATE orders SET external_id=%s, submit_state='accepted', sync_problem=NULL WHERE id=%s", external_id, order_id)
            set_status(tx, order_id, "Processing", "admin")
        else:
            tx.all("UPDATE orders SET submit_state='rejected' WHERE id=%s", order_id)
            set_status(tx, order_id, "Failed", "admin", note="Confirmed not placed")
        audit(tx, "admin", admin_id, "order.reconcile", order_id, "attached" if external_id else "refunded", ip)


def request_refill(cfg, user_id, order_id, reseller_id=None):
    with db.transaction() as tx:
        o = tx.one("SELECT o.* FROM orders o WHERE o.id=%s FOR UPDATE", order_id)
        if not o or (user_id is not None and o["user_id"] != user_id) or (reseller_id is not None and o["reseller_id"] != reseller_id):
            raise ApiError(404, "not_found", "Order not found")
        if not (o["refill_eligible"] and o["status"] == "Completed" and o["external_id"]):
            raise ApiError(409, "not_eligible", "This order is not eligible for a refill")
        if tx.one("SELECT 1 AS x FROM refill_requests WHERE order_id=%s AND status IN ('Requested','Processing','Unknown')", order_id):
            raise ApiError(409, "duplicate", "A refill is already in progress")
        if tx.one("SELECT 1 AS x FROM refill_requests WHERE order_id=%s AND created_at > now() - interval '24 hours'", order_id):
            raise ApiError(409, "too_soon", "Refill can be requested once every 24 hours")
        rid = tx.val("INSERT INTO refill_requests(order_id) VALUES (%s) RETURNING id", order_id)
    external, status = None, "Processing"
    try:
        result = provider.call(cfg, "refill", order=o["external_id"])
        external = result.get("refill") if isinstance(result, dict) else None
        if not isinstance(external, (str, int)):
            status, external = "Rejected" if isinstance(external, dict) else "Unknown", None
    except provider.ProviderError as e:
        status = "Unknown" if e.kind == "unknown" else "Failed"
    with db.transaction() as tx:
        tx.all("UPDATE refill_requests SET external_id=%s, status=%s WHERE id=%s",
               None if external is None else str(external), status, rid)
    return {"status": status, "id": rid}


def request_cancel(cfg, user_id, order_id, reseller_id=None):
    with db.transaction() as tx:
        o = tx.one("SELECT * FROM orders WHERE id=%s FOR UPDATE", order_id)
        if not o or (user_id is not None and o["user_id"] != user_id) or (reseller_id is not None and o["reseller_id"] != reseller_id):
            raise ApiError(404, "not_found", "Order not found")
        if not (o["cancel_eligible"] and o["status"] not in FINAL and o["external_id"]) or o["cancel_status"] in ("Requested", "Accepted", "Unknown"):
            raise ApiError(409, "not_eligible", "This order cannot be canceled")
        tx.all("UPDATE orders SET cancel_status='Requested' WHERE id=%s", order_id)
    status = "Rejected"
    try:
        result = provider.call(cfg, "cancel", orders=o["external_id"])
        if isinstance(result, list) and result and isinstance(result[0], dict):
            status = "Accepted" if str(result[0].get("cancel")) == "1" else "Rejected"
        else:
            status = "Unknown"
    except provider.ProviderError as e:
        status = "Unknown" if e.kind == "unknown" else "Rejected"
    with db.transaction() as tx:
        # Money moves only when a status sync reports Canceled or Partial.
        tx.all("UPDATE orders SET cancel_status=%s WHERE id=%s", status, order_id)
    return {"status": status}


def sync_refills(cfg):
    with db.transaction() as tx:
        rows = tx.all("SELECT id, external_id FROM refill_requests WHERE status='Processing' AND external_id IS NOT NULL LIMIT 100")
    if not rows:
        return
    try:
        data = provider.call(cfg, "refill_status", refills=",".join(r["external_id"] for r in rows))
    except provider.ProviderError:
        return
    states = {}
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict):
            states[str(item.get("refill"))] = item.get("status")
    with db.transaction() as tx:
        for r in rows:
            value = str(states.get(r["external_id"], "")).lower()
            new = {"completed": "Completed", "rejected": "Rejected"}.get(value)
            if new:
                tx.all("UPDATE refill_requests SET status=%s WHERE id=%s", new, r["id"])


def view(tx, order_id, user_id):
    o = tx.one(f"SELECT {CUSTOMER_COLUMNS}, refill_eligible, cancel_eligible FROM orders WHERE id=%s AND user_id=%s", order_id, user_id)
    if not o:
        raise ApiError(404, "not_found", "Order not found")
    o["can_refill"] = bool(o.pop("refill_eligible")) and o["status"] == "Completed"
    o["can_cancel"] = bool(o.pop("cancel_eligible")) and o["status"] not in FINAL and o["cancel_status"] in (None, "Rejected")
    o["refills"] = tx.all("SELECT status, created_at FROM refill_requests WHERE order_id=%s ORDER BY id DESC", order_id)
    if o["refills"] and o["refills"][0]["status"] in ("Requested", "Processing", "Unknown"):
        o["can_refill"] = False
    o["history"] = tx.all("SELECT status, created_at FROM order_status_history WHERE order_id=%s ORDER BY id", order_id)
    return o
