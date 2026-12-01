"""One tiny database layer: SQLite locally, Neon Postgres when DATABASE_URL is set.
SQL is written with ? placeholders and translated for Postgres."""
from __future__ import annotations

import sqlite3
import threading
from typing import Any, Dict, List, Optional, Sequence

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  name TEXT, capacity INTEGER, host_email TEXT,
  gap_minutes INTEGER, window_minutes INTEGER,
  status TEXT NOT NULL,            -- VALIDATION_FAILED | RUNNING | CLOSING | CLOSED
  errors TEXT,
  uploaded_at {REAL}, started_at {REAL}, deadline_at {REAL}, closed_at {REAL},
  total_headcount INTEGER
);
CREATE TABLE IF NOT EXISTS guests (
  event_id TEXT NOT NULL, guest_id TEXT NOT NULL, position INTEGER NOT NULL,
  name TEXT, email TEXT, vip INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'PENDING',  -- PENDING | YES | NO | OPTED_OUT | UNCLEAR
  plus_ones INTEGER NOT NULL DEFAULT 0,
  dietary TEXT NOT NULL DEFAULT '{}',
  reply_seq INTEGER NOT NULL DEFAULT 0,
  last_email_at {REAL},
  reminders INTEGER NOT NULL DEFAULT 0,
  clarifications INTEGER NOT NULL DEFAULT 0,
  clar_pending INTEGER NOT NULL DEFAULT 0,
  final_status TEXT, final_seats INTEGER,
  PRIMARY KEY (event_id, guest_id)
);
CREATE TABLE IF NOT EXISTS messages (
  message_id TEXT PRIMARY KEY,
  event_id TEXT, guest_id TEXT, from_email TEXT, subject TEXT, body TEXT,
  received_at {REAL}, processed INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0, classification TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
  idem_key TEXT PRIMARY KEY,
  event_id TEXT, guest_id TEXT, kind TEXT, to_email TEXT, subject TEXT, body TEXT,
  status TEXT NOT NULL,            -- claimed | sent | failed | unknown
  created_at {REAL}, sent_at {REAL}, error TEXT
);
CREATE TABLE IF NOT EXISTS lease (name TEXT PRIMARY KEY, expires_at {REAL} NOT NULL);
"""


class DB:
    def __init__(self, url: Optional[str] = None, path: Optional[str] = None):
        self.lock = threading.RLock()
        url = config.database_url() if url is None else url
        self.pg = url.startswith("postgres")
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row

            self.conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
        else:
            self.conn = sqlite3.connect(path or config.sqlite_path(), check_same_thread=False, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
        self.init_schema()

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.pg else sql

    def init_schema(self) -> None:
        ddl = SCHEMA.replace("{REAL}", "DOUBLE PRECISION" if self.pg else "REAL")
        with self.lock:
            if self.pg:
                self.conn.execute("SELECT pg_advisory_lock(7421001)")  # cold starts may race
            try:
                for stmt in ddl.split(";"):
                    if stmt.strip():
                        self.conn.execute(stmt)
            finally:
                if self.pg:
                    self.conn.execute("SELECT pg_advisory_unlock(7421001)")

    def q(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        with self.lock:
            cur = self.conn.execute(self._sql(sql), tuple(params))
            return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def x(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.lock:
            cur = self.conn.execute(self._sql(sql), tuple(params))
            return cur.rowcount

    def close(self) -> None:
        self.conn.close()
