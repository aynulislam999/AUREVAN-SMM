"""The only module that changes wallet balances. Every change writes a ledger row."""
from ..core import ApiError, money


def post(tx, user_id, amount, kind, reference, description, admin_id=None):
    """Apply a signed amount. Idempotent on `reference`. Returns False if already applied."""
    amount = money(amount)
    if amount == 0:
        return False
    w = tx.one("SELECT balance FROM wallets WHERE user_id=%s FOR UPDATE", user_id)
    if w is None:
        raise ApiError(404, "not_found", "Wallet not found")
    # Checked after the row lock, so concurrent callers see each other's writes.
    if tx.one("SELECT 1 AS x FROM wallet_transactions WHERE reference=%s", reference):
        return False
    balance = w["balance"] + amount
    if balance < 0:
        raise ApiError(402, "insufficient_funds", "Insufficient wallet balance")
    tx.all("UPDATE wallets SET balance=%s WHERE user_id=%s", balance, user_id)
    tx.all("INSERT INTO wallet_transactions(user_id,type,amount,balance_after,description,reference,admin_id) "
           "VALUES (%s,%s,%s,%s,%s,%s,%s)", user_id, kind, amount, balance, description, reference, admin_id)
    return True


def mismatches(tx):
    return tx.all("SELECT w.user_id, w.balance, COALESCE(SUM(t.amount),0) AS ledger FROM wallets w "
                  "LEFT JOIN wallet_transactions t ON t.user_id=w.user_id GROUP BY w.user_id, w.balance "
                  "HAVING w.balance <> COALESCE(SUM(t.amount),0)")


def post_reseller(tx, reseller_id, amount, kind, reference, description, admin_id=None):
    """Same guarantees as `post`, on the separate reseller wallet."""
    amount = money(amount)
    if amount == 0:
        return False
    w = tx.one("SELECT balance FROM reseller_wallets WHERE reseller_id=%s FOR UPDATE", reseller_id)
    if w is None:
        raise ApiError(404, "not_found", "Wallet not found")
    if tx.one("SELECT 1 AS x FROM reseller_transactions WHERE reference=%s", reference):
        return False
    balance = w["balance"] + amount
    if balance < 0:
        raise ApiError(402, "insufficient_funds", "Insufficient wallet balance")
    tx.all("UPDATE reseller_wallets SET balance=%s WHERE reseller_id=%s", balance, reseller_id)
    tx.all("INSERT INTO reseller_transactions(reseller_id,type,amount,balance_after,description,reference,admin_id) "
           "VALUES (%s,%s,%s,%s,%s,%s,%s)", reseller_id, kind, amount, balance, description, reference, admin_id)
    return True


def post_owner(tx, row, amount, kind, reference, description, admin_id=None):
    """`row` is an order or deposit: exactly one of user_id / reseller_id is set."""
    if row["reseller_id"] is not None:
        return post_reseller(tx, row["reseller_id"], amount, kind, reference, description, admin_id)
    return post(tx, row["user_id"], amount, kind, reference, description, admin_id)


def reseller_mismatches(tx):
    return tx.all("SELECT w.reseller_id FROM reseller_wallets w LEFT JOIN reseller_transactions t ON t.reseller_id=w.reseller_id "
                  "GROUP BY w.reseller_id, w.balance HAVING w.balance <> COALESCE(SUM(t.amount),0)")
