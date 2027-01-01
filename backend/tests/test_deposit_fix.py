"""Regression tests for automatic deposit verification."""
from app.services import deposits

H = lambda n: "0x" + format(n, "064x")


def _request(api, u, amount="10"):
    r = api.post("/api/v1/deposits", {"amount": amount}, u["token"])
    assert r.status_code == 200, r.text
    return r.json()


def _submit(api, u, d, h):
    return api.post(f"/api/v1/deposits/{d['id']}/submit", {"tx_hash": h}, u["token"])


def test_stuck_hashes_do_not_starve_a_real_payment(api):
    junk = api.user()
    for i in range(55):
        api.sql("INSERT INTO deposits(user_id,requested_amount,pay_amount,receiving_address,expires_at,status,tx_hash) "
                "VALUES (%s,1,1.000001,%s,now()+interval '1 day','Verifying',%s)", junk["id"], "0x" + "ab" * 20, H(1000 + i))
    u = api.user()
    d = _request(api, u)
    assert _submit(api, u, d, H(1)).json()["status"] == "Verifying"  # not mined yet
    api.chain.pay(H(1), float(d["pay_amount"]))
    for _ in range(3):
        deposits.verify_pending(api.cfg)
    assert api.balance(u) == float(d["pay_amount"])
    deposits.verify_pending(api.cfg)
    assert api.balance(u) == float(d["pay_amount"])  # never twice


def test_unknown_hash_is_rejected_and_can_be_resubmitted(api):
    u = api.user()
    d = _request(api, u)
    assert _submit(api, u, d, H(2)).json()["status"] == "Verifying"
    api.sql("UPDATE deposits SET submitted_at=now()-interval '3 hours' WHERE id=%s", d["id"])
    deposits.verify_pending(api.cfg)
    assert api.get(f"/api/v1/deposits/{d['id']}", u["token"]).json()["status"] == "Rejected"
    api.chain.pay(H(3), float(d["pay_amount"]))
    link = "https://bscscan.com/tx/" + H(3)
    assert _submit(api, u, d, "  " + link + " ").json()["status"] == "Confirmed"
    assert api.balance(u) == float(d["pay_amount"])


def test_wrong_transfers_are_never_credited(api):
    u = api.user()
    for n, kwargs in enumerate([{"to": "0x" + "ee" * 20}, {"contract": "0x" + "11" * 20}, {"status": 0}], start=10):
        d = _request(api, u)
        api.chain.pay(H(n), float(d["pay_amount"]), **kwargs)
        assert _submit(api, u, d, H(n)).json()["status"] in ("Rejected", "Failed")
    d = _request(api, u)
    api.chain.pay(H(20), float(d["pay_amount"]) - 1)  # short payment
    assert _submit(api, u, d, H(20)).json()["status"] == "Rejected"
    d = _request(api, u)
    api.chain.pay(H(21), float(d["pay_amount"]), block=999)  # too few confirmations
    assert _submit(api, u, d, H(21)).json()["status"] == "Verifying"
    assert api.balance(u) == 0
    api.chain.head = 2000
    deposits.verify_pending(api.cfg)
    assert api.balance(u) == float(d["pay_amount"])


def test_admin_payment_settings_and_diagnostics(api):
    t = api.admin()
    p = api.get("/api/admin/payment", t).json()
    assert p["ready"] and p["sources"]["address"] == "railway"
    # Saving the untouched form must not create overrides.
    r = api.post("/api/admin/payment", {"receiving_address": p["receiving_address"], "confirmations": p["confirmations"],
                                        "password": "correct-horse-battery"}, t)
    assert r.status_code == 200 and set(r.json()["sources"].values()) <= {"railway", "missing"}, r.text
    other = "0x" + "cd" * 20
    r = api.post("/api/admin/payment", {"receiving_address": other, "password": "correct-horse-battery"}, t)
    assert r.json()["sources"]["address"] == "admin" and r.json()["receiving_address"] == other
    assert api.post("/api/admin/payment/reset", {"password": "wrong"}, t).status_code == 403
    r = api.post("/api/admin/payment/reset", {"password": "correct-horse-battery"}, t)
    assert r.json()["sources"]["address"] == "railway"
    assert api.post("/api/admin/payment/test", {}, t).json()["ok"]
    api.chain.chain_id = 97
    assert not api.post("/api/admin/payment/test", {}, t).json()["ok"]
    assert api.post("/api/admin/payment/test", {}).status_code == 401
    # Unreadable saved values fall back to Railway instead of breaking the app.
    api.sql("INSERT INTO integration_settings(key,value_encrypted) VALUES ('receiving_address','garbage')")
    assert api.get("/api/v1/config").status_code == 200
    assert api.get("/api/admin/payment", t).json()["problems"]
