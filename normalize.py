"""Normalize raw transaction records to UTC and quarantine invalid rows."""

from datetime import datetime, timezone
import json
import math
import sqlite3
from typing import Any

REQUIRED_TEXT_FIELDS = ("tx_id", "customer_id", "tx_type", "direction", "channel")


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format with +00:00."""
    return datetime.now(timezone.utc).isoformat()


def normalize_timestamp(raw_ts: Any) -> str:
    """Parse an ISO-8601 timestamp with timezone and convert it to UTC +00:00."""
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        raise ValueError("timestamp must be a non-empty ISO-8601 string")

    candidate = raw_ts.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(f"unparseable timestamp: {raw_ts!r}") from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"timezone-naive timestamp is not allowed: {raw_ts!r}")

    return parsed.astimezone(timezone.utc).isoformat()


def _parse_positive_amount(raw_amount: Any) -> float:
    """Validate that an amount is a finite number greater than zero."""
    if isinstance(raw_amount, bool) or raw_amount is None:
        raise ValueError("amount must be a positive number")
    try:
        amount = float(raw_amount)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid amount: {raw_amount!r}") from exc

    if not math.isfinite(amount) or amount <= 0:
        raise ValueError(f"amount must be greater than zero: {raw_amount!r}")
    return amount


def normalize_transaction(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Validate and normalize one raw transaction dictionary."""
    if not isinstance(raw, dict):
        return None, "row must be a dictionary"

    cleaned: dict[str, str] = {}
    for field in REQUIRED_TEXT_FIELDS:
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip():
            return None, f"missing or blank required field: {field}"
        cleaned[field] = value.strip()

    try:
        ts_utc = normalize_timestamp(raw.get("timestamp"))
        amount = _parse_positive_amount(raw.get("amount"))
    except ValueError as exc:
        return None, str(exc)

    raw_country = raw.get("country")
    country = raw_country.strip().upper() if isinstance(raw_country, str) and raw_country.strip() else None

    raw_counterparty = raw.get("counterparty_id")
    counterparty_id = (
        raw_counterparty.strip()
        if isinstance(raw_counterparty, str) and raw_counterparty.strip()
        else None
    )

    normalized = {
        "tx_id": cleaned["tx_id"],
        "customer_id": cleaned["customer_id"],
        "timestamp": ts_utc,
        "tx_type": cleaned["tx_type"].upper(),
        "amount": amount,
        "direction": cleaned["direction"].upper(),
        "channel": cleaned["channel"].upper(),
        "counterparty_id": counterparty_id,
        "country": country,
        "raw_json": json.dumps(raw, sort_keys=True, default=str),
    }
    return normalized, None


def ingest_batch(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> dict[str, int]:
    """Ingest a batch of raw transactions, skipping duplicates and quarantining bad rows."""
    inserted = 0
    duplicates_skipped = 0
    quarantined = 0
    now_utc = _utc_now_iso()

    for raw in rows:
        normalized, error_reason = normalize_transaction(raw)
        if error_reason is not None or normalized is None:
            raw_tx_id = raw.get("tx_id") if isinstance(raw, dict) else None
            tx_id_str = str(raw_tx_id) if raw_tx_id is not None else None
            conn.execute(
                """
                INSERT INTO quarantined_transactions (tx_id, raw_payload, error_reason, quarantined_at)
                VALUES (?, ?, ?, ?)
                """,
                (tx_id_str, json.dumps(raw, sort_keys=True, default=str), error_reason or "invalid row", now_utc),
            )
            quarantined += 1
            continue

        cursor = conn.execute(
            """
            INSERT INTO transactions (
                tx_id, customer_id, timestamp, tx_type, amount,
                direction, channel, counterparty_id, country, raw_json
            )
            VALUES (
                :tx_id, :customer_id, :timestamp, :tx_type, :amount,
                :direction, :channel, :counterparty_id, :country, :raw_json
            )
            ON CONFLICT(tx_id) DO NOTHING
            """,
            normalized,
        )
        if cursor.rowcount == 1:
            inserted += 1
        else:
            duplicates_skipped += 1

    run_cursor = conn.execute(
        """
        INSERT INTO ingest_runs (
            total_rows, inserted, duplicates_skipped, quarantined, created_at
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (len(rows), inserted, duplicates_skipped, quarantined, now_utc),
    )
    conn.commit()

    return {
        "run_id": int(run_cursor.lastrowid),
        "total_rows": len(rows),
        "inserted": inserted,
        "duplicates_skipped": duplicates_skipped,
        "quarantined": quarantined,
    }
