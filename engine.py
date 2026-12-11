"""Evaluate normalized transactions against declarative AML rules and backtest rulesets."""

from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Any, Callable
from db import get_connection, init_db
from ruleset import compute_ruleset_hash, validate_ruleset


def _safe_num_cmp(fn: Callable[[float, float], bool]) -> Callable[[Any, Any], bool]:
    """Wrap a numeric comparison so missing values return False."""
    def _compare(actual: Any, target: Any) -> bool:
        if actual is None or target is None:
            return False
        try:
            return fn(float(actual), float(target))
        except (TypeError, ValueError):
            return False

    return _compare


_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    "gt": _safe_num_cmp(lambda a, b: a > b),
    "gte": _safe_num_cmp(lambda a, b: a >= b),
    "lt": _safe_num_cmp(lambda a, b: a < b),
    "lte": _safe_num_cmp(lambda a, b: a <= b),
    "eq": lambda a, b: a == b,
    "neq": lambda a, b: a != b,
    "in": lambda a, b: a in b if isinstance(b, (list, tuple, set)) else False,
    "not_in": lambda a, b: a not in b if isinstance(b, (list, tuple, set)) else False,
}


def _parse_utc(ts_str: str) -> datetime:
    """Parse a stored UTC ISO-8601 string into an aware datetime."""
    return datetime.fromisoformat(ts_str).astimezone(timezone.utc)


def _window_start_iso(
    ts_str: str, window_days: int = 0, window_hours: int = 0
) -> str:
    """Return the inclusive ISO-8601 start timestamp for [T - window, T]."""
    end_dt = _parse_utc(ts_str)
    return (end_dt - timedelta(days=window_days, hours=window_hours)).isoformat()


def _query_window_metrics(
    conn: sqlite3.Connection, tx: dict[str, Any], rule: dict[str, Any]
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    """Compute rolling window count, sum, inflow/outflow pass-through, and tx IDs."""
    window_days = int(rule.get("window_days") or 0)
    window_hours = int(rule.get("window_hours") or 0)
    if window_days <= 0 and window_hours <= 0:
        return {}, [tx["tx_id"]], {}

    start_iso = _window_start_iso(
        tx["timestamp"], window_days=window_days, window_hours=window_hours
    )
    filters = rule.get("aggregate_filters") or {}

    clauses = [
        "customer_id = ?",
        "timestamp >= ?",
        "timestamp <= ?",
    ]
    params: list[Any] = [tx["customer_id"], start_iso, tx["timestamp"]]

    if "tx_type" in filters:
        clauses.append("tx_type = ?")
        params.append(str(filters["tx_type"]).upper())
    if "direction" in filters:
        clauses.append("direction = ?")
        params.append(str(filters["direction"]).upper())
    if "amount_lt" in filters:
        clauses.append("amount < ?")
        params.append(float(filters["amount_lt"]))
    if "amount_gte" in filters:
        clauses.append("amount >= ?")
        params.append(float(filters["amount_gte"]))

    sql = (
        "SELECT tx_id, amount FROM transactions WHERE "
        + " AND ".join(clauses)
        + " ORDER BY timestamp ASC, tx_id ASC"
    )
    rows = conn.execute(sql, params).fetchall()
    tx_ids = [row["tx_id"] for row in rows]
    total_sum = round(sum(float(row["amount"]) for row in rows), 2)
    count_val = len(rows)

    flow_rows = conn.execute(
        """
        SELECT direction, COALESCE(SUM(amount), 0.0) AS dir_sum
        FROM transactions
        WHERE customer_id = ? AND timestamp >= ? AND timestamp <= ?
        GROUP BY direction
        """,
        (tx["customer_id"], start_iso, tx["timestamp"]),
    ).fetchall()
    flow_map = {r["direction"]: float(r["dir_sum"]) for r in flow_rows}
    inflow_sum = round(flow_map.get("IN", 0.0), 2)
    outflow_sum = round(flow_map.get("OUT", 0.0), 2)
    pass_through_ratio = (
        round(outflow_sum / inflow_sum, 4) if inflow_sum > 0 else 0.0
    )

    total_all = inflow_sum + outflow_sum
    ratio_val = round(total_sum / total_all, 4) if total_all > 0 else 0.0

    suffix = f"{window_days}d" if window_days > 0 else f"{window_hours}h"
    metrics: dict[str, Any] = {
        f"count_{suffix}": count_val,
        f"sum_{suffix}": total_sum,
        f"ratio_{suffix}": ratio_val,
        "inflow_sum": inflow_sum,
        "outflow_sum": outflow_sum,
        "pass_through_ratio": pass_through_ratio,
        f"inflow_sum_{suffix}": inflow_sum,
        f"outflow_sum_{suffix}": outflow_sum,
        f"pass_through_ratio_{suffix}": pass_through_ratio,
    }
    agg_def = {
        "window_days": window_days,
        "window_hours": window_hours,
        "window_start": start_iso,
        "window_end": tx["timestamp"],
        "filters": filters,
    }
    return metrics, tx_ids or [tx["tx_id"]], agg_def


def _query_dormancy_and_baseline(
    conn: sqlite3.Connection,
    tx: dict[str, Any],
    short_window_hours: int = 168,
    baseline_days: int = 30,
) -> dict[str, float]:
    """Compute dormancy_days, short-window count, and baseline_ratio for the customer."""
    prev_row = conn.execute(
        """
        SELECT timestamp FROM transactions
        WHERE customer_id = ? AND (timestamp < ? OR (timestamp = ? AND tx_id < ?))
        ORDER BY timestamp DESC, tx_id DESC
        LIMIT 1
        """,
        (tx["customer_id"], tx["timestamp"], tx["timestamp"], tx["tx_id"]),
    ).fetchone()

    if prev_row is None:
        dormancy_days = 0.0
    else:
        delta = _parse_utc(tx["timestamp"]) - _parse_utc(prev_row["timestamp"])
        dormancy_days = round(delta.total_seconds() / 86400.0, 2)

    short_start = _window_start_iso(tx["timestamp"], window_hours=short_window_hours)
    long_start = _window_start_iso(tx["timestamp"], window_days=baseline_days)
    short_count = conn.execute(
        """
        SELECT COUNT(*) FROM transactions
        WHERE customer_id = ? AND timestamp >= ? AND timestamp <= ?
        """,
        (tx["customer_id"], short_start, tx["timestamp"]),
    ).fetchone()[0]
    long_count = conn.execute(
        """
        SELECT COUNT(*) FROM transactions
        WHERE customer_id = ? AND timestamp >= ? AND timestamp <= ?
        """,
        (tx["customer_id"], long_start, tx["timestamp"]),
    ).fetchone()[0]

    short_days = max(short_window_hours / 24.0, 1.0)
    long_daily_avg = float(long_count) / float(max(baseline_days, 1))
    baseline_ratio = (
        round((float(short_count) / short_days) / long_daily_avg, 4)
        if long_daily_avg > 0
        else 0.0
    )
    return {
        "dormancy_days": dormancy_days,
        "tx_count_short": int(short_count),
        "baseline_daily_avg": round(long_daily_avg, 4),
        "baseline_ratio": baseline_ratio,
    }


def _rule_matches(
    rule: dict[str, Any], metrics: dict[str, Any]
) -> bool:
    """Evaluate all or any rule conditions against combined transaction metrics."""
    results = [
        _OPERATORS[cond["op"]](metrics.get(cond["field"]), cond["value"])
        for cond in rule["conditions"]
    ]
    return all(results) if rule["logic"] == "ALL" else any(results)


def evaluate_transactions(
    conn: sqlite3.Connection, ruleset: dict[str, Any]
) -> list[dict[str, Any]]:
    """Evaluate stored transactions against active rules and insert idempotent alerts."""
    rules = ruleset["rules"]
    ruleset_hash = ruleset["ruleset_hash"]
    now_utc = datetime.now(timezone.utc).isoformat()

    tx_rows = conn.execute(
        "SELECT * FROM transactions ORDER BY timestamp ASC, tx_id ASC"
    ).fetchall()

    created_alerts: list[dict[str, Any]] = []
    for row in tx_rows:
        tx = dict(row)

        for rule in rules:
            if not rule.get("enabled", True):
                continue

            base_metrics = _query_dormancy_and_baseline(
                conn,
                tx,
                short_window_hours=int(rule.get("short_window_hours") or 168),
                baseline_days=int(rule.get("baseline_days") or 30),
            )
            win_metrics, contributing_ids, agg_def = _query_window_metrics(conn, tx, rule)
            combined_metrics = {**tx, **base_metrics, **win_metrics}

            if not _rule_matches(rule, combined_metrics):
                continue

            evaluated_metrics = {
                cond["field"]: combined_metrics.get(cond["field"])
                for cond in rule["conditions"]
            }
            evidence = {
                "ruleset_hash": ruleset_hash,
                "rule_conditions": rule["conditions"],
                "aggregate_definitions": agg_def,
                "evaluated_metrics": evaluated_metrics,
                "contributing_tx_ids": contributing_ids,
            }
            evidence_json = json.dumps(evidence, sort_keys=True)
            alert_id = f"ALT_{rule['rule_id']}_{tx['tx_id']}"

            cursor = conn.execute(
                """
                INSERT INTO alerts (
                    alert_id, case_id, rule_id, tx_id, customer_id,
                    severity, mode, ruleset_hash, evidence_json, created_at
                )
                VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_id) DO NOTHING
                """,
                (
                    alert_id,
                    rule["rule_id"],
                    tx["tx_id"],
                    tx["customer_id"],
                    rule["severity"],
                    rule.get("mode", "ACTIVE"),
                    ruleset_hash,
                    evidence_json,
                    now_utc,
                ),
            )
            if cursor.rowcount == 1:
                created_alerts.append(
                    {
                        "alert_id": alert_id,
                        "case_id": None,
                        "rule_id": rule["rule_id"],
                        "tx_id": tx["tx_id"],
                        "customer_id": tx["customer_id"],
                        "severity": rule["severity"],
                        "mode": rule.get("mode", "ACTIVE"),
                        "ruleset_hash": ruleset_hash,
                        "evidence_json": evidence_json,
                        "created_at": now_utc,
                    }
                )

    conn.commit()
    return created_alerts


def backtest_ruleset(
    source_conn: sqlite3.Connection, rules: list[dict[str, Any]]
) -> dict[str, Any]:
    """Run candidate rules in an isolated in-memory database without mutating source_conn."""
    validated = validate_ruleset(rules)
    candidate_ruleset = {
        "rules": validated,
        "ruleset_hash": compute_ruleset_hash(validated),
    }

    mem_conn = get_connection(":memory:")
    init_db(mem_conn)
    tx_rows = source_conn.execute("SELECT * FROM transactions").fetchall()
    for row in tx_rows:
        mem_conn.execute(
            """
            INSERT INTO transactions (
                tx_id, customer_id, timestamp, tx_type, amount,
                direction, channel, counterparty_id, country, raw_json
            )
            VALUES (
                :tx_id, :customer_id, :timestamp, :tx_type, :amount,
                :direction, :channel, :counterparty_id, :country, :raw_json
            )
            """,
            dict(row),
        )
    mem_conn.commit()

    alerts = evaluate_transactions(mem_conn, candidate_ruleset)
    by_rule: dict[str, int] = {}
    for alert in alerts:
        rid = alert["rule_id"]
        by_rule[rid] = by_rule.get(rid, 0) + 1

    return {
        "ruleset_hash": candidate_ruleset["ruleset_hash"],
        "total_alerts": len(alerts),
        "alerts_by_rule": by_rule,
        "alerts": alerts,
    }
