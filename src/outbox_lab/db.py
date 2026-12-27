"""SQLite persistence and schema. All monetary values are integer minor units."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL UNIQUE,
  amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL REFERENCES orders(id),
  event_type TEXT NOT NULL,
  payload TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('queued','processing','retry','delivered','dead')),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at REAL NOT NULL,
  lease_until REAL,
  lease_token TEXT,
  last_error TEXT,
  created_at REAL NOT NULL,
  delivered_at REAL
);
CREATE INDEX IF NOT EXISTS idx_outbox_due ON outbox(status, next_attempt_at);
CREATE TABLE IF NOT EXISTS deliveries (
  event_id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  delivered_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL,
  at REAL NOT NULL
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = str(path)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    return conn


SCHEMA_VERSION = 2


@contextmanager
def connection(path: str | Path) -> Iterator[sqlite3.Connection]:
    """Open a connection and always close it (sqlite3's own context manager does not)."""
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


def initialize(path: str | Path) -> None:
    """Create the schema and apply forward-only migrations tracked in PRAGMA user_version."""
    with connection(path) as conn:
        conn.executescript(SCHEMA)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 2:
            # v1 databases (PR #1 MVP) have no fencing token on the outbox lease.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(outbox)")}
            if "lease_token" not in columns:
                conn.execute("ALTER TABLE outbox ADD COLUMN lease_token TEXT")
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
