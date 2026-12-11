"""Create and configure the five-table SQLite database for AML monitoring."""

from pathlib import Path
import sqlite3

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS transactions (
    tx_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    tx_type TEXT NOT NULL,
    amount REAL NOT NULL,
    direction TEXT NOT NULL,
    channel TEXT NOT NULL,
    counterparty_id TEXT,
    country TEXT,
    raw_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_transactions_customer_ts
    ON transactions (customer_id, timestamp);

CREATE TABLE IF NOT EXISTS quarantined_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_id TEXT,
    raw_payload TEXT NOT NULL,
    error_reason TEXT NOT NULL,
    quarantined_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    status TEXT NOT NULL,
    severity TEXT NOT NULL,
    assignee TEXT,
    disposition TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    case_id TEXT,
    rule_id TEXT NOT NULL,
    tx_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    severity TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'ACTIVE',
    ruleset_hash TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    total_rows INTEGER NOT NULL,
    inserted INTEGER NOT NULL,
    duplicates_skipped INTEGER NOT NULL,
    quarantined INTEGER NOT NULL,
    alerts_created INTEGER NOT NULL DEFAULT 0,
    cases_opened INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


def get_connection(db_path: str | Path = ":memory:") -> sqlite3.Connection:
    """Open a SQLite connection with row dictionary access and foreign keys enabled."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create the five core AML tables and indexes if they do not exist."""
    conn.executescript(SCHEMA_SQL)
    conn.commit()
