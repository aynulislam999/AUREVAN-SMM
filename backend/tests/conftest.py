"""Runs against a real PostgreSQL server named by TEST_DATABASE_URL (its schema is wiped)."""
import json
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs

import httpx2
import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import Config  # noqa: E402
from app.database import db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services import deposits, mailer, provider  # noqa: E402

DSN = os.environ.get("TEST_DATABASE_URL")
RECIPIENT = "0x" + "ab" * 20
ADMIN = ("owner@example.com", "correct-horse-battery")


def connector():
    try:
        import psycopg  # noqa: F401
        return lambda: db._PsycopgConn(DSN)
    except ImportError:
        from pgdriver import Conn
        return lambda: Conn(DSN)


class FakeProvider:
    def __init__(self):
        self.calls, self.mode, self.next_id = [], "ok", 1000
        self.statuses, self.currency = {}, "USD"

    def __call__(self, request):
        f = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append(f)
        a = f["action"]
        if a == "add":
            if self.mode == "timeout":
                raise httpx2.ReadTimeout("t", request=request)
            if self.mode == "down":
                raise httpx2.ConnectError("c", request=request)
            if self.mode == "error":
                return httpx2.Response(200, json={"error": "SECRET-PROVIDER-TEXT not enough funds"})
            self.next_id += 1
            return httpx2.Response(200, json={"order": self.next_id})
        if a == "balance":
            return httpx2.Response(200, json={"balance": "100", "currency": self.currency})
        if a == "services":
            return httpx2.Response(200, json=[
                {"service": 77, "name": "Followers smm-vendor.com", "type": "Default", "category": "Instagram", "rate": "1.00",
                 "min": "10", "max": "10000", "refill": True, "cancel": True},
                {"service": 78, "name": "Comments", "type": "Custom Comments", "category": "Instagram", "rate": "8",
                 "min": "10", "max": "100", "refill": False, "cancel": False}])
        if a == "status":
            if "order" in f:
                return httpx2.Response(200, json={"status": "In progress", "remains": "5"})
            return httpx2.Response(200, json={i: self.statuses.get(i, {"status": "In progress"}) for i in f["orders"].split(",")})
        if a == "refill":
            return httpx2.Response(200, json={"refill": "55"})
        if a == "cancel":
            return httpx2.Response(200, json=[{"order": int(f["orders"]), "cancel": 1}])
        if a == "refill_status":
            return httpx2.Response(200, json=[{"refill": 55, "status": "Completed"}])
        return httpx2.Response(200, json={"error": "unknown"})


class FakeChain:
    def __init__(self):
        self.receipts, self.head, self.chain_id, self.block_time = {}, 1000, 56, None

    def pay(self, tx_hash, amount, to=RECIPIENT, contract=deposits.OFFICIAL_USDT, status=1, block=900):
        units = int(amount * 10**18)
        self.receipts[tx_hash] = {"transactionHash": tx_hash, "status": hex(status), "blockNumber": hex(block), "logs": [
            {"address": contract, "topics": [deposits.TRANSFER_TOPIC, "0x" + "0" * 24 + "cd" * 20, "0x" + "0" * 24 + to[2:]], "data": hex(units)}]}

    def __call__(self, request):
        q = json.loads(request.content)
        m = q["method"]
        result = (hex(self.chain_id) if m == "eth_chainId" else hex(self.head) if m == "eth_blockNumber"
                  else {"timestamp": hex(self.block_time or int(time.time()))} if m == "eth_getBlockByNumber"
                  else self.receipts.get(q["params"][0]))
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})


class Api:
    def __init__(self, client, cfg, prov, chain):
        self.c, self.cfg, self.provider, self.chain = client, cfg, prov, chain
        self._admin = None

    def get(self, path, token=None, **kw):
        return self.c.get(path, headers={"authorization": f"Bearer {token}"} if token else {}, **kw)

    def post(self, path, body=None, token=None, key=None):
        h = {"authorization": f"Bearer {token}"} if token else {}
        if key:
            h["idempotency-key"] = key
        return self.c.post(path, json=body or {}, headers=h)

    def admin(self):
        if not self._admin:
            self._admin = self.post("/api/admin/login", {"email": ADMIN[0], "password": ADMIN[1]}).json()["access_token"]
        return self._admin

    def user(self, **extra):
        email = f"{uuid.uuid4().hex[:10]}@example.com"
        r = self.post("/api/v1/auth/register", {"email": email, "password": "password123", **extra})
        assert r.status_code == 200, r.text
        self.sql("DELETE FROM rate_limits")
        token = r.json()["access_token"]
        uid = self.sql("SELECT id FROM users WHERE email=%s", email)[0]["id"]
        return {"token": token, "id": uid, "email": email, "refresh": r.json()["refresh_token"]}

    def sql(self, sql, *p):
        with db.transaction() as tx:
            return tx.all(sql, *p)

    def fund(self, user, amount):
        r = self.post(f"/api/admin/customers/{user['id']}/adjust",
                      {"amount": str(amount), "reason": "test funding", "request_id": uuid.uuid4().hex}, self.admin())
        assert r.status_code == 200, r.text

    def balance(self, user):
        return float(self.get("/api/v1/wallet", user["token"]).json()["balance"])

    def service(self):
        self.post("/api/admin/integration/sync", token=self.admin())
        sid = self.sql("SELECT id FROM services WHERE external_id='77'")[0]["id"]
        assert self.post(f"/api/admin/services/{sid}", {"enabled": True}, self.admin()).status_code == 200
        return sid

    def order(self, user, sid, qty=1000, key=None, **extra):
        return self.post("/api/v1/orders", {"service_id": sid, "link": "https://example.com/p", "quantity": qty, **extra},
                         user["token"], key or uuid.uuid4().hex)


@pytest.fixture()
def api():
    if not DSN:
        pytest.skip("TEST_DATABASE_URL not set")
    cfg = Config({"DATABASE_URL": DSN, "JWT_SECRET": "t" * 40, "ADMIN_EMAIL": ADMIN[0], "ADMIN_PASSWORD": ADMIN[1],
                  "SMM_PROVIDER_API_URL": "https://smm-vendor.com/api/v2", "SMM_PROVIDER_API_KEY": "KEY-123",
                  "USDT_BEP20_RECEIVING_ADDRESS": RECIPIENT, "BSC_RPC_URL": "https://rpc.invalid"})
    conn = connector()
    c = conn()
    c.script("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    c.commit()
    c.close()
    prov, chain = FakeProvider(), FakeChain()
    provider.transport = httpx2.MockTransport(prov)
    deposits.transport = httpx2.MockTransport(chain)
    mailer.outbox = []
    with TestClient(create_app(cfg, conn, run_background=False)) as client:
        yield Api(client, cfg, prov, chain)
