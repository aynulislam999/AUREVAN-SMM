"""TEST-ONLY PostgreSQL driver over libpq, used when psycopg is not installed."""
import ctypes
import ctypes.util
import json
import re
from datetime import datetime
from decimal import Decimal

L = ctypes.CDLL(ctypes.util.find_library("pq") or "libpq.so.5")
P, S, I = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
for name, res, args in [
    ("PQconnectdb", P, [S]), ("PQstatus", I, [P]), ("PQerrorMessage", S, [P]), ("PQfinish", None, [P]),
    ("PQexec", P, [P, S]), ("PQexecParams", P, [P, S, I, P, ctypes.POINTER(S), P, P, I]), ("PQresultStatus", I, [P]),
    ("PQresultErrorMessage", S, [P]), ("PQntuples", I, [P]), ("PQnfields", I, [P]), ("PQfname", S, [P, I]),
    ("PQftype", ctypes.c_uint, [P, I]), ("PQgetvalue", S, [P, I, I]), ("PQgetisnull", I, [P, I, I]), ("PQclear", None, [P])]:
    fn = getattr(L, name)
    fn.restype, fn.argtypes = res, args


def _ts(v):
    return datetime.fromisoformat(v)


CONVERT = {17: lambda v: bytes.fromhex(v[2:]), 16: lambda v: v == "t", 20: int, 21: int, 23: int, 1700: Decimal, 1184: _ts, 3802: json.loads}


def _param(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return b"t" if v else b"f"
    if isinstance(v, bytes):
        return b"\\x" + v.hex().encode()
    if isinstance(v, datetime):
        return v.isoformat().encode()
    return str(v).encode()


class Conn:
    def __init__(self, dsn):
        self.c = L.PQconnectdb(dsn.encode())
        if L.PQstatus(self.c) != 0:
            raise RuntimeError(L.PQerrorMessage(self.c).decode())
        self._exec("SET timezone='UTC'")
        self._exec("BEGIN")

    def _result(self, r):
        try:
            if L.PQresultStatus(r) not in (1, 2):
                raise RuntimeError(L.PQresultErrorMessage(r).decode())
            cols = [(L.PQfname(r, i).decode(), L.PQftype(r, i)) for i in range(L.PQnfields(r))]
            return [{n: None if L.PQgetisnull(r, row, i) else CONVERT.get(t, str)(L.PQgetvalue(r, row, i).decode())
                     for i, (n, t) in enumerate(cols)} for row in range(L.PQntuples(r))]
        finally:
            L.PQclear(r)

    def _exec(self, sql):
        return self._result(L.PQexec(self.c, sql.encode()))

    def query(self, sql, params=()):
        if not params:
            return self._exec(sql)
        counter = iter(range(1, 1000))
        sql = re.sub(r"%s", lambda m: f"${next(counter)}", sql)
        values = (S * len(params))(*[_param(p) for p in params])
        return self._result(L.PQexecParams(self.c, sql.encode(), len(params), None, values, None, None, 0))

    def script(self, sql):
        self._exec(sql)

    def commit(self):
        self._exec("COMMIT")

    def rollback(self):
        self._exec("ROLLBACK")

    def close(self):
        L.PQfinish(self.c)
