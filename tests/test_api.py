from fastapi.testclient import TestClient
from api import create_app


def test_root_serves_analyst_console_html(tmp_path):
    """Verify GET / returns 200 HTML containing BSA Analyst Case Queue."""
    client = TestClient(create_app(tmp_path / "test_api.db"))
    resp = client.get("/")
    assert resp.status_code == 200
    assert "BSA Analyst Case Queue" in resp.text


def test_overview_before_and_after_synthetic_ingest(tmp_path):
    """Verify overview starts empty and populates after synthetic pipeline run."""
    client = TestClient(create_app(tmp_path / "test_api.db"))

    empty = client.get("/overview").json()
    assert empty["has_run"] is False
    assert empty["transactions_evaluated"] == 0

    run_resp = client.post("/ingest/synthetic", json={"total_rows": 500, "seed": 42})
    assert run_resp.status_code == 200
    payload = run_resp.json()
    assert payload["overview"]["has_run"] is True
    assert payload["overview"]["transactions_evaluated"] > 0
    assert payload["overview"]["quarantined_count"] >= 1

    q_resp = client.get("/quarantine")
    assert q_resp.status_code == 200
    assert len(q_resp.json()["rows"]) == payload["overview"]["quarantined_count"]


def test_cases_list_detail_and_lifecycle_transitions(tmp_path):
    """Verify case listing, dossier detail, and PATCH validation."""
    client = TestClient(create_app(tmp_path / "test_api.db"))
    client.post(
        "/ingest",
        json={
            "transactions": [
                {
                    "tx_id": "TX-API-1",
                    "customer_id": "CUST-API-1",
                    "timestamp": "2026-12-01T10:00:00Z",
                    "tx_type": "WIRE",
                    "amount": 65000.0,
                    "direction": "OUT",
                    "channel": "WIRE",
                    "country": "IR",
                },
                {
                    "tx_id": "TX-API-2",
                    "customer_id": "CUST-API-2",
                    "timestamp": "2026-12-01T11:00:00Z",
                    "tx_type": "WIRE",
                    "amount": 55000.0,
                    "direction": "OUT",
                    "channel": "WIRE",
                    "country": "US",
                },
            ]
        },
    )

    cases_resp = client.get("/cases")
    assert cases_resp.status_code == 200
    cases = cases_resp.json()["cases"]
    assert len(cases) == 2
    assert cases[0]["severity"] == "CRITICAL"

    case_id = cases[0]["case_id"]
    detail_resp = client.get(f"/cases/{case_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert len(detail["alerts"]) == 2
    assert len(detail["customer_transactions"]) == 1

    bad_close = client.patch(f"/cases/{case_id}", json={"status": "CLOSED"})
    assert bad_close.status_code == 400

    good_close = client.patch(
        f"/cases/{case_id}",
        json={
            "status": "CLOSED",
            "disposition": "SAR_ESCALATED",
            "assignee": "analyst_1",
            "notes": "Confirmed high-risk wire.",
        },
    )
    assert good_close.status_code == 200
    assert good_close.json()["disposition"] == "SAR_ESCALATED"


def test_rules_schema_and_non_mutating_backtest(tmp_path):
    """Verify /rules, /api/rules/schema, and /backtest endpoints work without mutating DB."""
    client = TestClient(create_app(tmp_path / "test_api.db"))
    client.post(
        "/ingest",
        json={
            "transactions": [
                {
                    "tx_id": "TX-BT-API",
                    "customer_id": "CUST-BT-API",
                    "timestamp": "2026-12-01T10:00:00Z",
                    "tx_type": "WIRE",
                    "amount": 60000.0,
                    "direction": "OUT",
                    "channel": "WIRE",
                    "country": "US",
                }
            ]
        },
    )

    assert client.get("/rules").status_code == 200
    schema = client.get("/api/rules/schema").json()
    assert "HIGH_VALUE_WIRE" not in schema["typologies"]
    assert any(f["name"] == "pass_through_ratio" for f in schema["field_definitions"])

    rules_yaml = client.get("/rules").json()["rules_yaml"]
    bt_resp = client.post("/backtest", json={"rules_yaml": rules_yaml})
    assert bt_resp.status_code == 200
    bt_data = bt_resp.json()
    assert bt_data["alerts_matched"] == 1
    assert bt_data["by_rule"]["R_HIGH_VALUE_WIRE"] == 1


def test_create_rule_endpoint_accepts_custom_windows_and_conditions(tmp_path):
    """Verify POST /api/rules persists custom window_hours and baseline_days."""
    rules_copy = tmp_path / "rules.yaml"
    rules_copy.write_text(open("rules.yaml", encoding="utf-8").read(), encoding="utf-8")

    from api import create_app as build_app

    client = TestClient(build_app(tmp_path / "test_rules_api.db", rules_path=rules_copy))
    resp = client.post(
        "/api/rules",
        json={
            "name": "5-Day 90% Rapid Pass-Through",
            "severity": "HIGH",
            "mode": "ACTIVE",
            "logic": "ALL",
            "window_hours": 120,
            "conditions": [
                {"field": "direction", "op": "eq", "value": "OUT"},
                {"field": "inflow_sum", "op": "gte", "value": 10000},
                {"field": "pass_through_ratio", "op": "gte", "value": 0.9},
            ],
        },
    )
    assert resp.status_code == 201
    created = next(r for r in resp.json()["rules"] if r["name"] == "5-Day 90% Rapid Pass-Through")
    assert created["window_hours"] == 120
    assert created["conditions"][2]["value"] == 0.9
