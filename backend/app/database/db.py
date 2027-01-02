"""Thin transaction wrapper. SQL uses %s placeholders (psycopg style).

`connector` returns an object with query(sql, params) -> list[dict], commit(),
rollback() and close(). Production uses psycopg; tests may inject another.
"""
import time
from contextlib import contextmanager
from pathlib import Path

_connector = None


class _PsycopgConn:
    def __init__(self, dsn):
        import psycopg
        from psycopg.rows import dict_row
        # A restarting database refuses connections briefly: wait instead of failing the request.
        for attempt in range(3):
            try:
                self.c = psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10, options="-c timezone=UTC")
                return
            except psycopg.OperationalError:
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)

    def query(self, sql, params=()):
        cur = self.c.execute(sql, params or None)
        return cur.fetchall() if cur.description else []

    def script(self, sql):
        self.c.execute(sql)

    def commit(self):
        self.c.commit()

    def rollback(self):
        self.c.rollback()

    def close(self):
        self.c.close()


def configure(dsn=None, connector=None):
    global _connector
    _connector = connector or (lambda: _PsycopgConn(dsn))


class Tx:
    def __init__(self, conn):
        self.conn = conn

    def all(self, sql, *params):
        return self.conn.query(sql, params)

    def one(self, sql, *params):
        rows = self.conn.query(sql, params)
        return rows[0] if rows else None

    def val(self, sql, *params):
        row = self.one(sql, *params)
        return next(iter(row.values())) if row else None


@contextmanager
def transaction():
    conn = _connector()
    try:
        yield Tx(conn)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate():
    conn = _connector()
    try:
        # Serialise concurrent boots.
        conn.query("SELECT pg_advisory_xact_lock(727001)")
        conn.query("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        done = {r["name"] for r in conn.query("SELECT name FROM schema_migrations")}
        for f in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            if f.name not in done:
                conn.script(f.read_text())
                conn.query("INSERT INTO schema_migrations(name) VALUES (%s)", (f.name,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
