import sqlite3
from db import get_connection, init_db


def test_init_db_creates_five_core_tables_and_index():
    """Verify init_db creates all five core tables and the customer timestamp index."""
    conn = get_connection(":memory:")
    init_db(conn)

    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    expected_tables = {
        "transactions",
        "quarantined_transactions",
        "cases",
        "alerts",
        "ingest_runs",
    }
    assert expected_tables.issubset(tables)

    indexes = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    assert "idx_transactions_customer_ts" in indexes


def test_init_db_is_idempotent():
    """Verify calling init_db twice on the same connection succeeds without error."""
    conn = get_connection(":memory:")
    init_db(conn)
    init_db(conn)
    assert isinstance(conn, sqlite3.Connection)
