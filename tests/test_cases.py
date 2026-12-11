import pytest
from cases import list_cases, route_alerts_to_cases, update_case
from db import get_connection, init_db
from engine import evaluate_transactions
from normalize import ingest_batch
from ruleset import load_ruleset


def test_route_alerts_groups_by_customer_and_ranks_by_severity():
    """Verify multiple alerts for one customer merge into one case ranked by severity."""
    conn = get_connection(":memory:")
    init_db(conn)
    ruleset = load_ruleset("rules.yaml")

    ingest_batch(
        conn,
        [
            {
                "tx_id": "TX-C1",
                "customer_id": "CUST-MULTI",
                "timestamp": "2026-12-01T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 60000.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "IR",
            },
            {
                "tx_id": "TX-C2",
                "customer_id": "CUST-LOW",
                "timestamp": "2026-12-01T11:00:00Z",
                "tx_type": "WIRE",
                "amount": 55000.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "US",
            },
        ],
    )
    evaluate_transactions(conn, ruleset)
    summary = route_alerts_to_cases(conn)

    assert summary["cases_opened"] == 2
    assert summary["alerts_linked"] == 3

    queue = list_cases(conn)
    assert len(queue) == 2
    assert queue[0]["customer_id"] == "CUST-MULTI"
    assert queue[0]["severity"] == "CRITICAL"
    assert queue[1]["customer_id"] == "CUST-LOW"
    assert queue[1]["severity"] == "HIGH"


def test_close_case_requires_valid_disposition_and_never_auto_reopens():
    """Verify closing requires disposition and new alerts open a fresh case."""
    conn = get_connection(":memory:")
    init_db(conn)
    ruleset = load_ruleset("rules.yaml")

    ingest_batch(
        conn,
        [
            {
                "tx_id": "TX-R1",
                "customer_id": "CUST-REOPEN",
                "timestamp": "2026-12-01T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 55000.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "US",
            }
        ],
    )
    evaluate_transactions(conn, ruleset)
    route_alerts_to_cases(conn)
    first_case = list_cases(conn)[0]

    with pytest.raises(ValueError, match="disposition"):
        update_case(conn, first_case["case_id"], status="CLOSED")

    closed = update_case(
        conn,
        first_case["case_id"],
        status="CLOSED",
        disposition="CLOSED_NO_ACTION",
        notes="Verified legitimate wire.",
    )
    assert closed["status"] == "CLOSED"

    ingest_batch(
        conn,
        [
            {
                "tx_id": "TX-R2",
                "customer_id": "CUST-REOPEN",
                "timestamp": "2026-12-02T10:00:00Z",
                "tx_type": "WIRE",
                "amount": 75000.0,
                "direction": "OUT",
                "channel": "WIRE",
                "country": "US",
            }
        ],
    )
    evaluate_transactions(conn, ruleset)
    route_alerts_to_cases(conn)

    all_cases = list_cases(conn)
    assert len(all_cases) == 2
    assert any(c["case_id"] == first_case["case_id"] and c["status"] == "CLOSED" for c in all_cases)
    assert any(c["case_id"] != first_case["case_id"] and c["status"] == "OPEN" for c in all_cases)
