import pytest
from db import get_connection, init_db
from normalize import ingest_batch, normalize_timestamp, normalize_transaction


def test_normalize_timestamp_converts_z_and_offsets_to_utc():
    """Verify Z and timezone offsets normalize to +00:00."""
    assert normalize_timestamp("2026-12-01T10:15:30Z") == "2026-12-01T10:15:30+00:00"
    assert (
        normalize_timestamp("2026-12-01T05:15:30-05:00")
        == "2026-12-01T10:15:30+00:00"
    )


def test_normalize_timestamp_rejects_naive_and_invalid_values():
    """Verify timezone-naive or unparseable timestamps raise ValueError."""
    with pytest.raises(ValueError):
        normalize_timestamp("2026-12-01T10:15:30")
    with pytest.raises(ValueError):
        normalize_timestamp("not-a-date")


def test_ingest_batch_handles_valid_duplicates_and_quarantine():
    """Verify valid rows insert, duplicate tx_id skips, and bad rows quarantine."""
    conn = get_connection(":memory:")
    init_db(conn)

    rows = [
        {
            "tx_id": "TX-1",
            "customer_id": "CUST-1",
            "timestamp": "2026-12-01T12:00:00Z",
            "tx_type": "wire",
            "amount": 5000.0,
            "direction": "out",
            "channel": "wire",
            "country": "US",
        },
        {
            "tx_id": "TX-1",
            "customer_id": "CUST-1",
            "timestamp": "2026-12-01T12:00:00Z",
            "tx_type": "wire",
            "amount": 5000.0,
            "direction": "out",
            "channel": "wire",
            "country": "US",
        },
        {
            "tx_id": "TX-BAD-AMT",
            "customer_id": "CUST-2",
            "timestamp": "2026-12-01T12:00:00Z",
            "tx_type": "cash",
            "amount": -50,
            "direction": "in",
            "channel": "cash",
        },
        {
            "tx_id": "TX-NAIVE-TS",
            "customer_id": "CUST-3",
            "timestamp": "2026-12-01T12:00:00",
            "tx_type": "cash",
            "amount": 100.0,
            "direction": "in",
            "channel": "cash",
        },
    ]

    summary = ingest_batch(conn, rows)
    assert summary["total_rows"] == 4
    assert summary["inserted"] == 1
    assert summary["duplicates_skipped"] == 1
    assert summary["quarantined"] == 2

    tx_rows = conn.execute("SELECT tx_id, timestamp, tx_type FROM transactions").fetchall()
    assert len(tx_rows) == 1
    assert tx_rows[0]["tx_id"] == "TX-1"
    assert tx_rows[0]["timestamp"] == "2026-12-01T12:00:00+00:00"
    assert tx_rows[0]["tx_type"] == "WIRE"

    q_rows = conn.execute(
        "SELECT tx_id, error_reason FROM quarantined_transactions ORDER BY id"
    ).fetchall()
    assert len(q_rows) == 2
    assert q_rows[0]["tx_id"] == "TX-BAD-AMT"
    assert q_rows[1]["tx_id"] == "TX-NAIVE-TS"

    run_row = conn.execute("SELECT * FROM ingest_runs").fetchone()
    assert run_row["total_rows"] == 4
    assert run_row["inserted"] == 1
    assert run_row["duplicates_skipped"] == 1
    assert run_row["quarantined"] == 2
