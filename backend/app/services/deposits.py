"""Receive-only USDT (BEP20) deposits. This module only READS the chain.

Each deposit request gets a unique exact amount. A transaction is credited only if it
was mined after the request was created AND pays exactly that amount, so a customer
cannot claim somebody else's public transaction hash.
"""
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext

import httpx2

from ..core import ApiError, audit, dec, get_secret, money, notify_user, now, rate_limit, setting
from ..database import db
from . import wallet

log = logging.getLogger("aurevan.deposits")
transport = None  # tests set an httpx2.MockTransport here

BSC_CHAIN_ID = 56
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
OFFICIAL_USDT = "0x55d398326f99059ff775485246999027b3197955"
ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
TX_HASH = re.compile(r"0x[0-9a-fA-F]{64}")


NOT_FOUND_LIMIT = timedelta(hours=2)
# admin setting key -> (name in the result, Railway variable, Config attribute)
SETTINGS = {"receiving_address": ("address", "USDT_BEP20_RECEIVING_ADDRESS", "receiving_address"),
            "usdt_contract": ("contract", "USDT_BEP20_CONTRACT_ADDRESS", "usdt_contract"),
            "rpc_url": ("rpc", "BSC_RPC_URL", "rpc_url"),
            "confirmations": ("confirmations", "BSC_CONFIRMATIONS", "confirmations")}


def _clean(value):
    """Pasted values often carry spaces, line breaks or quotes."""
    return str(value).strip().strip("'\"").strip()


def payment_config(tx, cfg):
    """A value saved in the Admin Panel wins over the Railway variable."""
    out, sources, unreadable = {}, {}, False
    for key, (name, _, attr) in SETTINGS.items():
        env = _clean(getattr(cfg, attr))
        try:
            saved = get_secret(tx, cfg, key, None)
        except ApiError:
            saved, unreadable = None, True
        saved = _clean(saved) if saved is not None else ""
        out[name] = saved or env
        sources[name] = "admin" if saved else "railway" if env else "missing"
    out["contract"] = out["contract"].lower()
    try:
        out["confirmations"] = max(1, int(out["confirmations"]))
    except ValueError:
        out["confirmations"] = 15
    out["sources"], out["unreadable"] = sources, unreadable
    return out


def problems(p):
    """Plain-language reasons why deposits cannot work."""
    found = []
    if p["unreadable"]:
        found.append("Saved admin values cannot be decrypted (SETTINGS_ENCRYPTION_KEY or JWT_SECRET changed). "
                     "Railway variables are used instead. Save the values again or reset them.")
    if not ADDRESS.fullmatch(p["address"]):
        found.append("The receiving address is missing or is not a 42-character 0x address.")
    if p["contract"] != OFFICIAL_USDT:
        found.append("The token contract is not the official USDT contract on BNB Smart Chain.")
    if not p["rpc"].startswith(("https://", "http://")):
        found.append("The BSC RPC URL is missing or does not start with https://.")
    return found


def ready(p):
    return bool(ADDRESS.fullmatch(p["address"]) and p["contract"] == OFFICIAL_USDT and p["rpc"].startswith(("https://", "http://")))


def diagnose(cfg):
    """Read-only test of the configured RPC endpoint, for the Admin Panel."""
    with db.transaction() as tx:
        p = payment_config(tx, cfg)
    checks = [{"name": "Settings", "ok": ready(p), "detail": " ".join(problems(p)) or "Complete"}]
    if not p["rpc"]:
        return {"ok": False, "checks": checks}
    try:
        chain = int(_rpc(p["rpc"], "eth_chainId", []), 16)
        checks.append({"name": "Network", "ok": chain == BSC_CHAIN_ID,
                       "detail": "BNB Smart Chain mainnet" if chain == BSC_CHAIN_ID else f"The RPC is for chain {chain}, not 56"})
        head = int(_rpc(p["rpc"], "eth_blockNumber", []), 16)
        checks.append({"name": "Latest block", "ok": head > 0, "detail": str(head)})
        _rpc(p["rpc"], "eth_getTransactionReceipt", ["0x" + "0" * 64])
        checks.append({"name": "Transaction lookup", "ok": True, "detail": "Receipts can be read"})
    except Exception as exc:
        checks.append({"name": "RPC request", "ok": False,
                       "detail": f"Failed ({type(exc).__name__}). Check the URL, its API key and rate limits."})
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def _owner(user_id, reseller_id):
    return ("reseller_id", reseller_id) if reseller_id is not None else ("user_id", user_id)


def create(cfg, user_id, amount, reseller_id=None):
    col, owner = _owner(user_id, reseller_id)
    with db.transaction() as tx:
        p = payment_config(tx, cfg)
        if not ready(p):
            raise ApiError(503, "unavailable", "Deposits are not available right now")
        if reseller_id is None and not tx.val("SELECT can_deposit FROM users WHERE id=%s", user_id):
            raise ApiError(403, "restricted", "Deposits are restricted on this account")
        amount = dec(amount, "Amount", Decimal(setting(tx, "min_deposit")), Decimal(setting(tx, "max_deposit")))
        amount = amount.quantize(Decimal("0.01"))
        # Serialise amount allocation.
        tx.all("SELECT pg_advisory_xact_lock(727002)")
        if tx.val(f"SELECT count(*) FROM deposits WHERE {col}=%s AND status='Pending' AND expires_at>now()", owner) >= 3:
            raise ApiError(429, "too_many", "Complete or wait for your open deposits first")
        for _ in range(50):
            pay = amount + Decimal(secrets.randbelow(9999) + 1) / Decimal(1_000_000)
            if not tx.one("SELECT 1 AS x FROM deposits WHERE pay_amount=%s AND status IN ('Pending','Verifying') "
                          "AND created_at > now() - interval '7 days'", pay):
                break
        else:
            raise ApiError(503, "busy", "Please try again")
        did = tx.val(f"INSERT INTO deposits({col},requested_amount,pay_amount,receiving_address,expires_at) "
                     "VALUES (%s,%s,%s,%s,%s) RETURNING id", owner, amount, pay, p["address"], now() + timedelta(hours=24))
        return view(tx, did, user_id, reseller_id)


def view(tx, deposit_id, user_id, reseller_id=None):
    col, owner = _owner(user_id, reseller_id)
    d = tx.one("SELECT id, requested_amount, pay_amount, receiving_address, tx_hash, credited_amount, confirmations, "
               f"status, reason, created_at, expires_at, verified_at FROM deposits WHERE id=%s AND {col}=%s", deposit_id, owner)
    if not d:
        raise ApiError(404, "not_found", "Deposit not found")
    d["network"] = "BNB Smart Chain (BEP20)"
    d["asset"] = "USDT"
    return d


def submit(cfg, user_id, deposit_id, tx_hash, reseller_id=None):
    col, owner = _owner(user_id, reseller_id)
    tx_hash = _clean(tx_hash or "").lower()
    # Accept a pasted explorer link as well as the bare hash.
    link = re.fullmatch(r"https://(?:www\.)?bscscan\.com/tx/(0x[0-9a-f]{64})/?(?:[?#].*)?", tx_hash)
    if link:
        tx_hash = link.group(1)
    if not TX_HASH.fullmatch(tx_hash):
        raise ApiError(422, "invalid_hash", "That is not a valid transaction hash")
    rate_limit(f"deposit-submit:{col}:{owner}", 20, 3600)
    with db.transaction() as tx:
        d = tx.one(f"SELECT * FROM deposits WHERE id=%s AND {col}=%s FOR UPDATE", deposit_id, owner)
        if not d:
            raise ApiError(404, "not_found", "Deposit not found")
        if d["status"] in ("Confirmed", "Verifying"):
            raise ApiError(409, "already", "This deposit already has a transaction")
        if tx.val(f"SELECT count(*) FROM deposits WHERE {col}=%s AND status='Verifying'", owner) >= 5:
            raise ApiError(429, "too_many", "Several payments are still being verified. Please wait for them first.")
        if tx.one("SELECT 1 AS x FROM credited_hashes WHERE tx_hash=%s", tx_hash) or \
                tx.one(f"SELECT 1 AS x FROM deposits WHERE tx_hash=%s AND {col}=%s AND status IN ('Verifying','Confirmed')", tx_hash, owner):
            raise ApiError(409, "duplicate_hash", "This transaction has already been submitted")
        tx.all("UPDATE deposits SET tx_hash=%s, status='Verifying', reason=NULL, confirmations=NULL, submitted_at=now(), checked_at=NULL WHERE id=%s", tx_hash, deposit_id)
    try:
        verify(cfg, deposit_id)
    except Exception:
        # The hash is saved; the background verifier will try again.
        log.exception("immediate verification failed deposit=%s", deposit_id)
    with db.transaction() as tx:
        return view(tx, deposit_id, user_id, reseller_id)


def _rpc(url, method, params):
    with httpx2.Client(timeout=20, transport=transport) as client:
        r = client.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    body = r.json()
    if r.status_code != 200 or "error" in body or "result" not in body:
        raise ValueError("rpc error")
    return body["result"]


def _inspect(p, tx_hash, expected, created_at):
    """Return (outcome, reason, received_amount, confirmations).
    outcome: confirmed | waiting | rejected | failed"""
    rpc = p["rpc"]
    if int(_rpc(rpc, "eth_chainId", []), 16) != BSC_CHAIN_ID:
        return "waiting", "Verification service misconfigured (wrong network)", None, None
    if p["contract"] != OFFICIAL_USDT:
        return "waiting", "Verification service misconfigured (token contract)", None, None
    receipt = _rpc(rpc, "eth_getTransactionReceipt", [tx_hash])
    if receipt is None:
        return "waiting", "Not found on BNB Smart Chain yet. Make sure you sent on the BEP20 network.", None, None
    if str(receipt.get("transactionHash", "")).lower() != tx_hash:
        return "waiting", "Verification service returned a mismatched record", None, None
    if int(receipt.get("status", "0x0"), 16) != 1:
        return "failed", "The transaction failed on the blockchain", None, None
    recipient = "0x" + "0" * 24 + p["recipient"][2:].lower()
    units = 0
    for entry in receipt.get("logs", []):
        topics = [t.lower() for t in entry.get("topics", [])]
        if (str(entry.get("address", "")).lower() == p["contract"] and len(topics) == 3
                and topics[0] == TRANSFER_TOPIC and topics[2] == recipient and not entry.get("removed")):
            units += int(entry["data"], 16)
    if units == 0:
        return "rejected", "No official USDT transfer to the receiving address was found", None, None
    with localcontext() as ctx:
        ctx.prec = 60
        received = Decimal(units) / Decimal(10**18)
    block = int(receipt["blockNumber"], 16)
    confirmations = int(_rpc(rpc, "eth_blockNumber", []), 16) - block + 1
    header = _rpc(rpc, "eth_getBlockByNumber", [hex(block), False])
    mined = datetime.fromtimestamp(int(header["timestamp"], 16), timezone.utc)
    if mined < created_at - timedelta(minutes=2):
        return "rejected", "The transaction is older than this deposit request", received, confirmations
    if received != expected:
        word = "less than" if received < expected else "different from"
        return "rejected", f"Amount received is {word} the exact amount requested. Contact support.", received, confirmations
    if confirmations < p["confirmations"]:
        return "waiting", f"Waiting for confirmations ({max(confirmations, 0)}/{p['confirmations']})", received, confirmations
    return "confirmed", "Verified", received, confirmations


def verify(cfg, deposit_id):
    with db.transaction() as tx:
        d = tx.one("SELECT * FROM deposits WHERE id=%s AND status='Verifying'", deposit_id)
        if not d:
            return
        p = payment_config(tx, cfg)
    # Verify against the address shown to the customer when the request was made.
    p["recipient"] = d["receiving_address"]
    try:
        outcome, reason, received, confirmations = _inspect(p, d["tx_hash"], d["pay_amount"], d["created_at"])
    except Exception as exc:
        log.warning("verification error deposit=%s type=%s", deposit_id, type(exc).__name__)
        outcome, reason, received, confirmations = "waiting", "The blockchain service did not answer. Verification will be retried.", None, None
    since = d["submitted_at"] or d["created_at"]
    if outcome == "waiting" and reason.startswith("Not found") and since < now() - NOT_FOUND_LIMIT:
        outcome, reason = "rejected", "No such transaction on BNB Smart Chain. Check the hash and network, then submit again."
    elif outcome == "waiting" and since < now() - timedelta(days=3):
        outcome, reason = "failed", "Could not be verified in time. Contact support."

    with db.transaction() as tx:
        cur = tx.one("SELECT * FROM deposits WHERE id=%s FOR UPDATE", deposit_id)
        if cur["status"] != "Verifying" or cur["tx_hash"] != d["tx_hash"]:
            return
        if outcome != "waiting" or reason != cur["reason"]:
            tx.all("INSERT INTO deposit_verification_records(deposit_id,outcome,detail) VALUES (%s,%s,%s)", deposit_id, outcome, reason)
        if outcome == "confirmed":
            claimed = tx.one("INSERT INTO credited_hashes(tx_hash,deposit_id) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING tx_hash",
                             cur["tx_hash"], deposit_id)
            if not claimed:
                outcome, reason = "rejected", "This transaction was already credited"
            else:
                amount = money(received)
                wallet.post_owner(tx, cur, amount, "deposit", f"deposit:{cur['tx_hash']}", f"USDT deposit #{deposit_id}")
                tx.all("UPDATE deposits SET status='Confirmed', reason=NULL, received_amount=%s, credited_amount=%s, "
                       "confirmations=%s, verified_at=now() WHERE id=%s", received, amount, confirmations, deposit_id)
                notify_user(tx, cur["user_id"], "deposit", "Deposit confirmed", f"${amount:.2f} added to your wallet.")
                return
        status = {"rejected": "Rejected", "failed": "Failed", "waiting": "Verifying"}[outcome]
        tx.all("UPDATE deposits SET status=%s, reason=%s, received_amount=%s, confirmations=%s WHERE id=%s",
               status, reason, received, confirmations, deposit_id)
        if status != "Verifying":
            notify_user(tx, cur["user_id"], "deposit", "Deposit not verified", reason)


def verify_pending(cfg):
    """Least recently checked first, so stuck hashes can never block new payments."""
    with db.transaction() as tx:
        ids = [r["id"] for r in tx.all("SELECT id FROM deposits WHERE status='Verifying' ORDER BY checked_at NULLS FIRST, id LIMIT 50")]
    for i in ids:
        try:
            with db.transaction() as tx:
                tx.all("UPDATE deposits SET checked_at=clock_timestamp() WHERE id=%s", i)
            verify(cfg, i)
        except Exception:
            log.exception("verification failed deposit=%s", i)


def manual_credit(tx, admin_id, deposit_id, amount, reason, ip=None):
    """Exceptional credit for a real but mismatched payment. Burns the hash so it cannot be reused."""
    d = tx.one("SELECT * FROM deposits WHERE id=%s FOR UPDATE", deposit_id)
    if not d or d["status"] not in ("Rejected", "Failed") or not d["tx_hash"]:
        raise ApiError(409, "not_allowed", "Only a rejected or failed deposit with a hash can be credited")
    if d["received_amount"] is None:
        raise ApiError(409, "not_allowed", "No on-chain payment to the receiving address was found for this hash")
    amount = money(dec(amount, "Amount", Decimal("0.000001"), d["received_amount"]))
    if not tx.one("INSERT INTO credited_hashes(tx_hash,deposit_id) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING tx_hash",
                  d["tx_hash"], deposit_id):
        raise ApiError(409, "duplicate_hash", "This transaction was already credited")
    wallet.post_owner(tx, d, amount, "admin_adjustment", f"deposit:{d['tx_hash']}", f"Manual deposit credit #{deposit_id}", admin_id)
    tx.all("UPDATE deposits SET status='Confirmed', credited_amount=%s, reason=%s, verified_at=now() WHERE id=%s",
           amount, "Manually approved", deposit_id)
    audit(tx, "admin", admin_id, "deposit.manual_credit", deposit_id, f"{amount}: {reason}", ip)
    notify_user(tx, d["user_id"], "deposit", "Deposit confirmed", f"${amount:.2f} added to your wallet.")
