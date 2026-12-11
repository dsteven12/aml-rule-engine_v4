import json
from db import get_connection, init_db
from engine import backtest_ruleset, evaluate_transactions
from normalize import ingest_batch
from ruleset import load_ruleset


def test_evaluate_transactions_detects_structuring_and_records_audit_evidence():
    """Verify 7-day cash structuring triggers one alert with full evidence_json."""
    conn = get_connection(":memory:")
    init_db(conn)
    ruleset = load_ruleset("rules.yaml")

    rows = [
        {
            "tx_id": "TX-S1",
            "customer_id": "CUST-STR",
            "timestamp": "2026-12-01T10:00:00Z",
            "tx_type": "CASH",
            "amount": 9000.0,
            "direction": "IN",
            "channel": "CASH",
            "country": "US",
        },
        {
            "tx_id": "TX-S2",
            "customer_id": "CUST-STR",
            "timestamp": "2026-12-03T10:00:00Z",
            "tx_type": "CASH",
            "amount": 9500.0,
            "direction": "IN",
            "channel": "CASH",
            "country": "US",
        },
        {
            "tx_id": "TX-S3",
            "customer_id": "CUST-STR",
            "timestamp": "2026-12-05T10:00:00Z",
            "tx_type": "CASH",
            "amount": 9200.0,
            "direction": "IN",
            "channel": "CASH",
            "country": "US",
        },
        {
            "tx_id": "TX-CTR",
            "customer_id": "CUST-CTR",
            "timestamp": "2026-12-05T11:00:00Z",
            "tx_type": "CASH",
            "amount": 10000.0,
            "direction": "IN",
            "channel": "CASH",
            "country": "US",
        },
    ]
    ingest_batch(conn, rows)
    alerts = evaluate_transactions(conn, ruleset)

    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["alert_id"] == "ALT_R_STRUCTURING_7D_TX-S3"
    assert alert["rule_id"] == "R_STRUCTURING_7D"

    evidence = json.loads(alert["evidence_json"])
    assert evidence["ruleset_hash"] == ruleset["ruleset_hash"]
    assert evidence["evaluated_metrics"]["count_7d"] == 3
    assert evidence["evaluated_metrics"]["sum_7d"] == 27700.0
    assert evidence["contributing_tx_ids"] == ["TX-S1", "TX-S2", "TX-S3"]


def test_evaluate_transactions_is_idempotent_and_skips_disabled_rules():
    """Verify re-running evaluation creates no duplicate alerts and skips disabled rules."""
    conn = get_connection(":memory:")
    init_db(conn)
    ruleset = load_ruleset("rules.yaml")
    for rule in ruleset["rules"]:
        if rule["rule_id"] == "R_HIGH_RISK_COUNTRY":
            rule["enabled"] = False

    ingest_batch(
        conn,
        [
            {
                "tx_id": "TX-W1",
                "customer_id": "CUST-W",
                "timestamp": "2026-12-02T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 55000.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "IR",
            }
        ],
    )

    first = evaluate_transactions(conn, ruleset)
    second = evaluate_transactions(conn, ruleset)

    assert len(first) == 1
    assert first[0]["rule_id"] == "R_HIGH_VALUE_WIRE"
    assert second == []


def test_backtest_ruleset_runs_in_memory_without_mutating_source_db():
    """Verify backtest_ruleset compares candidate rules without changing live alerts."""
    conn = get_connection(":memory:")
    init_db(conn)
    ingest_batch(
        conn,
        [
            {
                "tx_id": "TX-BT1",
                "customer_id": "CUST-BT",
                "timestamp": "2026-12-02T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 60000.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "US",
            }
        ],
    )

    candidate_rules = [
        {
            "rule_id": "R_HIGH_VALUE_WIRE",
            "name": "High-Value Wire Transfer",
            "severity": "HIGH",
            "enabled": True,
            "mode": "ACTIVE",
            "logic": "ALL",
            "conditions": [
                {"field": "tx_type", "op": "eq", "value": "WIRE"},
                {"field": "amount", "op": "gte", "value": 75000},
            ],
        }
    ]

    result = backtest_ruleset(conn, candidate_rules)
    assert result["total_alerts"] == 0
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_evaluate_transactions_detects_configurable_rapid_movement():
    """Verify configurable window_hours computes inflow_sum and pass_through_ratio."""
    conn = get_connection(":memory:")
    init_db(conn)
    ingest_batch(
        conn,
        [
            {
                "tx_id": "TX-RM-IN",
                "customer_id": "CUST-RM",
                "timestamp": "2026-12-01T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 20000.0,
                "direction": "IN",
                "channel": "WIRE",
                "country": "US",
            },
            {
                "tx_id": "TX-RM-OUT",
                "customer_id": "CUST-RM",
                "timestamp": "2026-12-05T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 18400.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "US",
            },
        ],
    )
    ruleset = {
        "ruleset_hash": "hash-rm",
        "rules": [
            {
                "rule_id": "R_RAPID_5D_90",
                "name": "5-Day Rapid Pass-Through",
                "severity": "HIGH",
                "enabled": True,
                "mode": "ACTIVE",
                "logic": "ALL",
                "window_hours": 120,
                "conditions": [
                    {"field": "direction", "op": "eq", "value": "OUT"},
                    {"field": "inflow_sum", "op": "gte", "value": 10000},
                    {"field": "pass_through_ratio", "op": "gte", "value": 0.90},
                ],
            }
        ],
    }

    alerts = evaluate_transactions(conn, ruleset)
    assert len(alerts) == 1
    assert alerts[0]["tx_id"] == "TX-RM-OUT"
    evidence = json.loads(alerts[0]["evidence_json"])
    assert evidence["evaluated_metrics"]["inflow_sum"] == 20000.0
    assert evidence["evaluated_metrics"]["pass_through_ratio"] == 0.92


def test_evaluate_transactions_detects_configurable_velocity_spike():
    """Verify configurable short_window_hours and baseline_days detect velocity spikes."""
    conn = get_connection(":memory:")
    init_db(conn)
    rows = [
        {
            "tx_id": f"TX-VEL-BASE-{i}",
            "customer_id": "CUST-VEL",
            "timestamp": f"2026-10-{(i % 20) + 1:02d}T10:00:00Z",
            "tx_type": "ACH",
            "amount": 100.0,
            "direction": "IN",
            "channel": "ACH",
            "country": "US",
        }
        for i in range(10)
    ]
    rows.extend(
        [
            {
                "tx_id": f"TX-VEL-SPIKE-{i}",
                "customer_id": "CUST-VEL",
                "timestamp": f"2026-12-01T10:{i:02d}:00Z",
                "tx_type": "ACH",
                "amount": 250.0,
                "direction": "IN",
                "channel": "ACH",
                "country": "US",
            }
            for i in range(10)
        ]
    )
    ingest_batch(conn, rows)
    ruleset = {
        "ruleset_hash": "hash-vel",
        "rules": [
            {
                "rule_id": "R_VEL_24H_90D",
                "name": "24h Velocity vs 90d Baseline",
                "severity": "HIGH",
                "enabled": True,
                "mode": "ACTIVE",
                "logic": "ALL",
                "short_window_hours": 24,
                "baseline_days": 90,
                "conditions": [
                    {"field": "tx_count_short", "op": "gte", "value": 10},
                    {"field": "baseline_ratio", "op": "gte", "value": 5.0},
                ],
            }
        ],
    }

    alerts = evaluate_transactions(conn, ruleset)
    assert len(alerts) == 1
    assert alerts[0]["tx_id"] == "TX-VEL-SPIKE-9"
    evidence = json.loads(alerts[0]["evidence_json"])
    assert evidence["evaluated_metrics"]["tx_count_short"] == 10
    assert evidence["evaluated_metrics"]["baseline_ratio"] >= 5.0
