"""Database access. All application state lives here (invariant 8).

SQLite by default (local use, tests). If the location is a postgres:// URL (Neon on Vercel) the same SQL is
run on Postgres. SQL is written once with '?' placeholders and portable syntax; this class adapts it.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS leases(
  name TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  expires_at {REAL} NOT NULL
);

CREATE TABLE IF NOT EXISTS events(
  id {PK},
  event_id TEXT NOT NULL,
  event_name TEXT NOT NULL,
  capacity INTEGER NOT NULL,
  host_email TEXT NOT NULL,
  reminder_gap_minutes INTEGER NOT NULL,
  window_minutes INTEGER NOT NULL,
  status TEXT NOT NULL,
  created_at {REAL} NOT NULL,
  first_email_at {REAL},
  deadline_at {REAL},
  closed_at {REAL},
  errors_json TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_active_event ON events(event_id)
  WHERE status IN ('RUNNING','CLOSED');

CREATE TABLE IF NOT EXISTS guests(
  eid INTEGER NOT NULL REFERENCES events(id),
  guest_id TEXT NOT NULL,
  name TEXT NOT NULL,
  email TEXT NOT NULL,
  vip INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'PENDING',
  plus_ones INTEGER NOT NULL DEFAULT 0,
  dietary_json TEXT NOT NULL DEFAULT '[]',
  yes_seq INTEGER,
  replied_at {REAL},
  last_email_at {REAL},
  PRIMARY KEY(eid, guest_id)
);

CREATE TABLE IF NOT EXISTS messages(
  seq {PK},
  msg_key TEXT NOT NULL UNIQUE,
  eid INTEGER,
  guest_id TEXT,
  received_at {REAL} NOT NULL,
  body TEXT NOT NULL,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  result_json TEXT
);

CREATE TABLE IF NOT EXISTS outbox(
  seq {PK},
  idem_key TEXT NOT NULL UNIQUE,
  eid INTEGER NOT NULL,
  guest_id TEXT,
  kind TEXT NOT NULL,
  to_addr TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at {REAL} NOT NULL,
  sent_at {REAL},
  error TEXT
);
CREATE INDEX IF NOT EXISTS ix_outbox_guest ON outbox(eid, guest_id, kind);
"""


def is_postgres_url(location: str) -> bool:
    return location.startswith(("postgres://", "postgresql://"))


class Database:
    def __init__(self, location: str):
        self.path = location
        self.is_pg = is_postgres_url(location)
        self.lock = threading.RLock()
        self._depth = 0
        if self.is_pg:
            import psycopg
            self._psycopg = psycopg
            self.IntegrityError = psycopg.errors.IntegrityError
        else:
            self.IntegrityError = sqlite3.IntegrityError
        self.conn = None
        self._connect()
        schema = SCHEMA.replace("{PK}", "SERIAL PRIMARY KEY" if self.is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT") \
                       .replace("{REAL}", "DOUBLE PRECISION" if self.is_pg else "REAL")
        stmts = [s.strip() for s in schema.split(";") if s.strip()]
        with self.lock:
            if self.is_pg:
                # Several serverless instances can cold-start together: serialise schema creation, otherwise
                # concurrent CREATE TABLE IF NOT EXISTS races on pg_type ("duplicate key ... pg_type_typname_nsp_index").
                for attempt in (1, 2, 3):
                    try:
                        with self.conn.transaction():
                            self.conn.execute("SELECT pg_advisory_xact_lock(727274)")
                            for stmt in stmts:
                                self.conn.execute(stmt)
                        break
                    except self._psycopg.errors.UniqueViolation:
                        if attempt == 3:
                            raise
            else:
                for stmt in stmts:
                    self.conn.execute(stmt)

    # ---------------------------------------------------------------- connection
    def _connect(self) -> None:
        if self.is_pg:
            from psycopg.rows import dict_row
            # prepare_threshold=None: safe behind Neon's pgbouncer (transaction pooling)
            self.conn = self._psycopg.connect(self.path, autocommit=True, row_factory=dict_row,
                                              prepare_threshold=None, connect_timeout=15)
        else:
            self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
            if self.path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self.conn.execute("PRAGMA foreign_keys=ON")

    def _run(self, sql: str, params=()):
        if not self.is_pg:
            return self.conn.execute(sql, params)
        sql = sql.replace("?", "%s")
        try:
            return self.conn.execute(sql, params)
        except self._psycopg.OperationalError:
            if self._depth:
                raise
            self._connect()  # serverless / idle connections get dropped: reconnect once
            return self.conn.execute(sql, params)

    # ---------------------------------------------------------------- API
    @contextmanager
    def tx(self):
        with self.lock:
            if self._depth:
                yield
                return
            self._run("BEGIN" if self.is_pg else "BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
            except BaseException:
                self._run("ROLLBACK")
                raise
            else:
                self._run("COMMIT")
            finally:
                self._depth = 0

    def execute(self, sql: str, params=()):
        with self.lock:
            return self._run(sql, params)

    def one(self, sql: str, params=()):
        with self.lock:
            return self._run(sql, params).fetchone()

    def all(self, sql: str, params=()):
        with self.lock:
            return self._run(sql, params).fetchall()

    def insert_id(self, sql: str, params=()) -> int:
        """INSERT into a table whose primary key is `id` and return the new id."""
        with self.lock:
            if self.is_pg:
                return self._run(sql + " RETURNING id", params).fetchone()["id"]
            return self._run(sql, params).lastrowid

    # ---------------------------------------------------------------- leases
    def try_lease(self, name: str, owner: str, ttl_seconds: float) -> bool:
        """Cross-process mutual exclusion (several serverless invocations may overlap). Uses wall time."""
        now = time.time()
        with self.lock:
            self._run("INSERT INTO leases(name,owner,expires_at) VALUES(?,?,0) ON CONFLICT(name) DO NOTHING",
                      (name, owner))
            cur = self._run("UPDATE leases SET owner=?, expires_at=? WHERE name=? AND (expires_at < ? OR owner=?)",
                            (owner, now + ttl_seconds, name, now, owner))
            return cur.rowcount == 1

    def release_lease(self, name: str, owner: str) -> None:
        self.execute("UPDATE leases SET expires_at=0 WHERE name=? AND owner=?", (name, owner))
