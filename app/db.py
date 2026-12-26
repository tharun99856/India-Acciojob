from __future__ import annotations

import json
import logging
import sqlite3
import threading
from typing import Any, Iterable

log = logging.getLogger("askfirst.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    id {ID},
    key_hash TEXT NOT NULL UNIQUE,
    key_enc TEXT NOT NULL,
    name TEXT,
    from_eval INTEGER NOT NULL DEFAULT 0,
    webhook_token TEXT,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS ndr_events (
    id {ID},
    tenant_id BIGINT NOT NULL,
    ndr_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    UNIQUE (tenant_id, ndr_id)
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    tenant_id BIGINT NOT NULL,
    ndr_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    brand TEXT,
    reason_code TEXT,
    remark TEXT,
    attempt_no INTEGER,
    cod_amount DOUBLE PRECISION,
    payment_mode TEXT,
    city TEXT,
    pincode TEXT,
    line1 TEXT,
    first_name TEXT,
    phone_hash TEXT,
    preferred_lang TEXT,
    lang TEXT NOT NULL,
    state TEXT NOT NULL,
    asking TEXT,
    collected TEXT NOT NULL DEFAULT '{}',
    pending TEXT,
    unclear INTEGER NOT NULL DEFAULT 0,
    pin_fails INTEGER NOT NULL DEFAULT 0,
    takeover INTEGER NOT NULL DEFAULT 0,
    needs_desk TEXT,
    outcome TEXT,
    from_eval INTEGER NOT NULL DEFAULT 0,
    opener_sent INTEGER NOT NULL DEFAULT 0,
    reminder_sent INTEGER NOT NULL DEFAULT 0,
    reminder_at DOUBLE PRECISION,
    llm_calls INTEGER NOT NULL DEFAULT 0,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    first_out_at DOUBLE PRECISION,
    last_out_at DOUBLE PRECISION,
    first_in_at DOUBLE PRECISION,
    last_in_at DOUBLE PRECISION,
    resolved_at DOUBLE PRECISION,
    UNIQUE (tenant_id, ndr_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id {ID},
    conversation_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_conv ON messages (conversation_id, id);

CREATE TABLE IF NOT EXISTS outbox (
    id {ID},
    idem_key TEXT NOT NULL UNIQUE,
    tenant_id BIGINT NOT NULL,
    conversation_id TEXT,
    awb TEXT NOT NULL,
    ndr_id TEXT,
    action TEXT NOT NULL,
    path TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    last_http INTEGER,
    response TEXT,
    actor TEXT NOT NULL DEFAULT 'agent',
    flagged INTEGER NOT NULL DEFAULT 0,
    next_try_at DOUBLE PRECISION,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS outbox_awb ON outbox (tenant_id, awb, status);

CREATE TABLE IF NOT EXISTS timeline (
    id {ID},
    tenant_id BIGINT NOT NULL,
    awb TEXT NOT NULL,
    conversation_id TEXT,
    kind TEXT NOT NULL,
    detail TEXT,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS timeline_awb ON timeline (tenant_id, awb, id);

CREATE TABLE IF NOT EXISTS opt_outs (
    phone_hash TEXT PRIMARY KEY,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_events (
    id {ID},
    conversation_id TEXT,
    kind TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);
"""


class Database:
    def __init__(self, url: str):
        self.url = url
        self.fell_back = False
        self.lock = threading.RLock()
        if url.startswith("postgres://") or url.startswith("postgresql://"):
            import psycopg

            self.kind = "postgres"
            self.conn = self._pg_connect()
        else:
            self.kind = "sqlite"
            path = url.split("sqlite:///", 1)[1] if url.startswith("sqlite:///") else url
            self.conn = sqlite3.connect(path or ":memory:", check_same_thread=False, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
        self.init_schema()

    def _pg_connect(self):
        import psycopg

        return psycopg.connect(self.url, autocommit=True, connect_timeout=10)

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "postgres" else sql

    def _run(self, sql: str, params: Iterable[Any]):
        args = tuple(int(p) if isinstance(p, bool) else p for p in params)
        try:
            return self.conn.execute(self._sql(sql), args)
        except Exception as exc:
            if self.kind != "postgres" or not is_connection_error(exc):
                raise
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = self._pg_connect()
            return self.conn.execute(self._sql(sql), args)

    def init_schema(self) -> None:
        idcol = "BIGSERIAL PRIMARY KEY" if self.kind == "postgres" else "INTEGER PRIMARY KEY AUTOINCREMENT"
        ddl = SCHEMA.replace("{ID}", idcol)
        if self.kind == "sqlite":
            ddl = ddl.replace("DOUBLE PRECISION", "REAL")
        with self.lock:
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                self._run(stmt, ())

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.lock:
            cur = self._run(sql, params)
            return cur.rowcount

    def insert(self, sql: str, params: Iterable[Any] = ()) -> int | None:
        with self.lock:
            cur = self._run(sql + " RETURNING id", params)
            row = cur.fetchone()
            return None if row is None else row[0]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self.lock:
            cur = self._run(sql, params)
            row = cur.fetchone()
            return self._row(cur, row)

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            cur = self._run(sql, params)
            return [self._row(cur, r) for r in cur.fetchall()]

    def _row(self, cur, row) -> dict | None:
        if row is None:
            return None
        if isinstance(row, sqlite3.Row):
            return dict(row)
        cols = [c.name for c in cur.description]
        return dict(zip(cols, row))

    def close(self) -> None:
        with self.lock:
            self.conn.close()


def is_connection_error(exc: BaseException) -> bool:
    return type(exc).__name__ in ("OperationalError", "InterfaceError")


def open_database(url: str, fallback_url: str) -> Database:
    try:
        return Database(url)
    except Exception as exc:
        if not url.startswith(("postgres://", "postgresql://")) or not is_connection_error(exc):
            raise
        log.error("Postgres is unreachable (%s); running on a local SQLite file until the next restart",
                  type(exc).__name__)
        db = Database(fallback_url)
        db.fell_back = True
        return db


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def loads(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    return json.loads(s)


_db: Database | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        from .config import settings

        _db = open_database(settings.database_url, settings.fallback_database_url)
    return _db


def set_db(db: Database | None) -> None:
    global _db
    _db = db
