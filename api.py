"""Serve the AML Analyst Console and REST API endpoints via FastAPI."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
import yaml
from cases import get_case_detail, list_cases, route_alerts_to_cases, update_case
from db import get_connection, init_db
from engine import backtest_ruleset, evaluate_transactions
from generate_data import generate_dataset
from normalize import ingest_batch
from ruleset import compute_ruleset_hash, load_ruleset, validate_ruleset

STATIC_INDEX_PATH = Path(__file__).parent / "static" / "index.html"

COUNTRY_LABELS = {
    "KP": "North Korea (KP)",
    "IR": "Iran (IR)",
    "MM": "Myanmar (MM)",
    "SY": "Syria (SY)",
    "RU": "Russia (RU)",
    "BY": "Belarus (BY)",
    "CU": "Cuba (CU)",
    "AF": "Afghanistan (AF)",
    "CD": "DR Congo (CD)",
    "HT": "Haiti (HT)",
    "LB": "Lebanon (LB)",
    "LY": "Libya (LY)",
    "NG": "Nigeria (NG)",
    "PK": "Pakistan (PK)",
    "SD": "Sudan (SD)",
    "SO": "Somalia (SO)",
    "SS": "South Sudan (SS)",
    "VE": "Venezuela (VE)",
    "VN": "Vietnam (VN)",
    "YE": "Yemen (YE)",
    "ZA": "South Africa (ZA)",
    "US": "United States (US)",
    "GB": "United Kingdom (GB)",
    "CA": "Canada (CA)",
    "DE": "Germany (DE)",
    "SG": "Singapore (SG)",
    "MX": "Mexico (MX)",
    "FR": "France (FR)",
    "JP": "Japan (JP)",
}

TYPOLOGY_PROFILES = {
    "STRUCTURING": {
        "label": "Cash Structuring",
        "example_name": "Cash Structuring Below CTR",
        "default_severity": "HIGH",
        "default_logic": "ALL",
        "window_days": 7,
        "typical_logic": "ALL conditions must pass",
        "illustrative_threshold": "3+ cash deposits < $10,000 summing >= $15,000",
        "window": "7-day rolling window",
        "mandatory_fields": ["tx_type", "direction", "amount", "count_7d", "sum_7d"],
        "recommended_fields": ["channel"],
        "default_conditions": [
            {"field": "tx_type", "op": "eq", "value": "CASH"},
            {"field": "direction", "op": "eq", "value": "IN"},
            {"field": "amount", "op": "lt", "value": 10000},
            {"field": "count_7d", "op": "gte", "value": 3},
            {"field": "sum_7d", "op": "gte", "value": 15000},
        ],
        "key_caveat": "Exclude exact $10,000 deposits handled by CTR filing.",
    },
    "HIGH_RISK_GEO": {
        "label": "High-Risk Jurisdiction",
        "example_name": "Sanctioned Corridor Activity",
        "default_severity": "CRITICAL",
        "default_logic": "ALL",
        "typical_logic": "ALL conditions must pass",
        "illustrative_threshold": "Country in sanctioned or FATF list",
        "window": "Single transaction",
        "mandatory_fields": ["country"],
        "recommended_fields": ["amount", "tx_type"],
        "default_conditions": [
            {"field": "country", "op": "in", "value": ["IR", "KP", "SY", "MM"]},
        ],
        "key_caveat": "Keep country codes uppercase ISO-3166 alpha-2.",
    },
    "DORMANT_REACTIVATION": {
        "label": "Dormant Reactivation",
        "example_name": "Dormant Account Spike",
        "default_severity": "MEDIUM",
        "default_logic": "ALL",
        "typical_logic": "ALL conditions must pass",
        "illustrative_threshold": "dormancy_days >= 90 and amount >= $10,000",
        "window": "Customer history",
        "mandatory_fields": ["dormancy_days", "amount"],
        "recommended_fields": ["baseline_ratio"],
        "default_conditions": [
            {"field": "dormancy_days", "op": "gte", "value": 90},
            {"field": "amount", "op": "gte", "value": 10000},
        ],
        "key_caveat": "First-ever transaction for a customer reports dormancy_days = 0.0.",
    },
    "RAPID_MOVEMENT": {
        "label": "Rapid Movement (Pass-Through)",
        "example_name": "Rapid Pass-Through Movement",
        "default_severity": "HIGH",
        "default_logic": "ALL",
        "window_hours": 48,
        "typical_logic": "ALL conditions must pass",
        "illustrative_threshold": "inflow_sum >= $10,000 and pass_through_ratio >= 0.80 in 48h (or 0.90 in 120h)",
        "window": "48h (or 120h / 5 days)",
        "mandatory_fields": ["direction", "inflow_sum", "pass_through_ratio"],
        "recommended_fields": ["amount", "tx_type"],
        "default_conditions": [
            {"field": "direction", "op": "eq", "value": "OUT"},
            {"field": "inflow_sum", "op": "gte", "value": 10000},
            {"field": "pass_through_ratio", "op": "gte", "value": 0.80},
        ],
        "key_caveat": "Zero inbound volume returns pass_through_ratio = 0.0 safely.",
    },
    "VELOCITY_SPIKE": {
        "label": "Velocity Spike",
        "example_name": "Inbound Velocity vs Baseline",
        "default_severity": "HIGH",
        "default_logic": "ALL",
        "short_window_hours": 24,
        "baseline_days": 90,
        "typical_logic": "ALL conditions must pass",
        "illustrative_threshold": "10+ tx in 24h and >= 5x the 90-day daily average",
        "window": "24h vs 90d baseline",
        "mandatory_fields": ["tx_count_short", "baseline_ratio"],
        "recommended_fields": ["direction", "amount"],
        "default_conditions": [
            {"field": "tx_count_short", "op": "gte", "value": 10},
            {"field": "baseline_ratio", "op": "gte", "value": 5.0},
        ],
        "key_caveat": "Adjust short_window_hours (24h/168h) and baseline_days (30d/90d) per bank policy.",
    },
}


class CasePatchRequest(BaseModel):
    """Request body for updating a case."""

    status: str | None = None
    assignee: str | None = None
    disposition: str | None = None
    notes: str | None = None


class BacktestRequest(BaseModel):
    """Request body for non-mutating YAML ruleset backtesting."""

    rules_yaml: str


class IngestRequest(BaseModel):
    """Request body for custom transaction batch ingestion."""

    transactions: list[dict[str, Any]] = Field(default_factory=list)


class SyntheticIngestRequest(BaseModel):
    """Request body for synthetic pipeline execution."""

    total_rows: int = 5000
    seed: int = 42


class CreateRuleRequest(BaseModel):
    """Request body for creating a new immutable rule."""

    rule_id: str | None = None
    name: str
    severity: str = "HIGH"
    mode: str = "ACTIVE"
    logic: str = "ALL"
    window_days: int | None = None
    window_hours: int | None = None
    short_window_hours: int | None = None
    baseline_days: int | None = None
    aggregate_filters: dict[str, Any] | None = None
    conditions: list[dict[str, Any]]


def _build_overview(conn: sqlite3.Connection, rules_path: Path) -> dict[str, Any]:
    """Compute live KPI counts and ruleset metadata from SQLite."""
    ruleset = load_ruleset(rules_path)
    run_count = conn.execute("SELECT COUNT(*) FROM ingest_runs").fetchone()[0]
    tx_count = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    q_count = conn.execute("SELECT COUNT(*) FROM quarantined_transactions").fetchone()[0]
    alert_count = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    open_cases = conn.execute(
        "SELECT COUNT(*) FROM cases WHERE status = 'OPEN'"
    ).fetchone()[0]
    in_review_cases = conn.execute(
        "SELECT COUNT(*) FROM cases WHERE status = 'IN_REVIEW'"
    ).fetchone()[0]
    closed_cases = conn.execute(
        "SELECT COUNT(*) FROM cases WHERE status = 'CLOSED'"
    ).fetchone()[0]
    sar_escalations = conn.execute(
        "SELECT COUNT(*) FROM cases WHERE disposition = 'SAR_ESCALATED'"
    ).fetchone()[0]
    monitored_customers = conn.execute(
        "SELECT COUNT(DISTINCT customer_id) FROM transactions"
    ).fetchone()[0]

    return {
        "has_run": run_count > 0,
        "ingest_runs": run_count,
        "transactions_evaluated": tx_count,
        "quarantined_count": q_count,
        "alerts_generated": alert_count,
        "active_cases": open_cases + in_review_cases,
        "open_cases": open_cases,
        "in_review_cases": in_review_cases,
        "closed_cases": closed_cases,
        "sar_escalations": sar_escalations,
        "monitored_customers": monitored_customers,
        "ruleset_version": f"v{len(ruleset['rules'])}",
        "ruleset_hash": ruleset["ruleset_hash"],
    }


def _save_rules_yaml(rules_path: Path, rules: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate and persist a rules list back to rules.yaml."""
    validated = validate_ruleset(rules)
    rules_path.write_text(
        yaml.safe_dump({"rules": validated}, sort_keys=False),
        encoding="utf-8",
    )
    return {"rules": validated, "ruleset_hash": compute_ruleset_hash(validated)}


def create_app(
    db_path: str | Path = "aml.db",
    rules_path: str | Path = "rules.yaml",
) -> FastAPI:
    """Create and configure the FastAPI application for the AML Analyst Console."""
    app = FastAPI(title="BSA Analyst Console API", version="1.0.0")
    db_target = Path(db_path)
    rules_target = Path(rules_path)

    with get_connection(db_target) as boot_conn:
        init_db(boot_conn)

    @contextmanager
    def get_conn() -> Iterator[sqlite3.Connection]:
        """Yield a SQLite connection and close it when the request finishes."""
        conn = get_connection(db_target)
        init_db(conn)
        try:
            yield conn
        finally:
            conn.close()

    @app.get("/", include_in_schema=False, response_class=HTMLResponse)
    def serve_console() -> HTMLResponse:
        """Serve the single-file BSA Analyst Console HTML page."""
        if not STATIC_INDEX_PATH.exists():
            raise HTTPException(status_code=404, detail="static/index.html not found")
        return HTMLResponse(STATIC_INDEX_PATH.read_text(encoding="utf-8"))

    @app.get("/overview")
    def overview() -> dict[str, Any]:
        """Return KPI summary metrics and active ruleset metadata."""
        with get_conn() as conn:
            return _build_overview(conn, rules_target)

    @app.get("/quarantine")
    def quarantine() -> dict[str, Any]:
        """Return quarantined transactions ordered newest first."""
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM quarantined_transactions ORDER BY id DESC"
            ).fetchall()
            return {"rows": [dict(r) for r in rows]}

    @app.get("/rules")
    def get_rules() -> dict[str, Any]:
        """Return raw rules.yaml text, parsed rules, and SHA-256 hash."""
        raw_yaml = rules_target.read_text(encoding="utf-8")
        ruleset = load_ruleset(rules_target)
        return {
            "rules_yaml": raw_yaml,
            "ruleset": ruleset["rules"],
            "ruleset_hash": ruleset["ruleset_hash"],
        }

    @app.get("/api/rules/schema")
    def get_rules_schema() -> dict[str, Any]:
        """Return standardized rule builder metadata and country labels."""
        return {
            "severities": ["LOW", "MEDIUM", "HIGH", "CRITICAL"],
            "logic_modes": ["ALL", "ANY"],
            "modes": ["ACTIVE", "SHADOW"],
            "typologies": list(TYPOLOGY_PROFILES.keys()),
            "topology_profiles": TYPOLOGY_PROFILES,
            "fields": {
                "tx_type": ["CASH", "WIRE", "ACH", "CARD"],
                "direction": ["IN", "OUT"],
                "channel": ["CASH", "WIRE", "ACH", "CARD"],
                "country": list(COUNTRY_LABELS.keys()),
                "value_labels": COUNTRY_LABELS,
            },
            "field_definitions": [
                {"name": "tx_type", "label": "Transaction Type", "type": "enum", "options": ["CASH", "WIRE", "ACH", "CARD"]},
                {"name": "direction", "label": "Direction", "type": "enum", "options": ["IN", "OUT"]},
                {"name": "channel", "label": "Channel", "type": "enum", "options": ["CASH", "WIRE", "ACH", "CARD"]},
                {"name": "country", "label": "Country", "type": "enum", "options": list(COUNTRY_LABELS.keys())},
                {"name": "amount", "label": "Amount (USD)", "type": "number"},
                {"name": "count_7d", "label": "7-Day Count", "type": "number"},
                {"name": "sum_7d", "label": "7-Day Sum (USD)", "type": "number"},
                {"name": "inflow_sum", "label": "Window Inflow Sum (USD)", "type": "number"},
                {"name": "outflow_sum", "label": "Window Outflow Sum (USD)", "type": "number"},
                {"name": "pass_through_ratio", "label": "Pass-Through Ratio (0.0–1.0)", "type": "number"},
                {"name": "tx_count_short", "label": "Short-Window Tx Count", "type": "number"},
                {"name": "baseline_ratio", "label": "Baseline Velocity Ratio", "type": "number"},
                {"name": "dormancy_days", "label": "Dormancy Days", "type": "number"},
            ],
        }

    @app.patch("/api/rules/{rule_id}/toggle")
    def toggle_rule(rule_id: str) -> dict[str, Any]:
        """Enable or disable one rule in rules.yaml without manual YAML edits."""
        ruleset = load_ruleset(rules_target)
        found = False
        for rule in ruleset["rules"]:
            if rule["rule_id"] == rule_id:
                rule["enabled"] = not rule.get("enabled", True)
                found = True
                break
        if not found:
            raise HTTPException(status_code=404, detail=f"rule not found: {rule_id}")
        updated = _save_rules_yaml(rules_target, ruleset["rules"])
        return updated

    @app.post("/api/rules", status_code=201)
    def create_rule(body: CreateRuleRequest) -> dict[str, Any]:
        """Validate and append a new immutable rule to rules.yaml."""
        ruleset = load_ruleset(rules_target)
        rule_id = body.rule_id
        if not rule_id:
            slug = re.sub(r"[^A-Za-z0-9]+", "_", body.name.strip()).strip("_").upper()
            rule_id = f"RULE_{slug}"
        new_rule: dict[str, Any] = {
            "rule_id": rule_id,
            "name": body.name,
            "severity": body.severity,
            "enabled": True,
            "mode": body.mode,
            "logic": body.logic,
            "conditions": body.conditions,
        }
        if body.window_days is not None:
            new_rule["window_days"] = body.window_days
        if body.window_hours is not None:
            new_rule["window_hours"] = body.window_hours
        if body.short_window_hours is not None:
            new_rule["short_window_hours"] = body.short_window_hours
        if body.baseline_days is not None:
            new_rule["baseline_days"] = body.baseline_days
        if body.aggregate_filters is not None:
            new_rule["aggregate_filters"] = body.aggregate_filters
        try:
            updated = _save_rules_yaml(rules_target, [*ruleset["rules"], new_rule])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated

    @app.get("/cases")
    def get_cases(
        status: str | None = Query(default=None),
        search: str | None = Query(default=None),
        typology: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Return enriched cases filtered by status, search term, and typology."""
        with get_conn() as conn:
            try:
                cases_list = list_cases(conn, status=status)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            enriched: list[dict[str, Any]] = []
            for case_row in cases_list:
                alerts = conn.execute(
                    """
                    SELECT a.alert_id, a.rule_id, a.tx_id, a.created_at, t.amount
                    FROM alerts a
                    LEFT JOIN transactions t ON a.tx_id = t.tx_id
                    WHERE a.case_id = ?
                    ORDER BY a.created_at ASC
                    """,
                    (case_row["case_id"],),
                ).fetchall()
                typologies = sorted({a["rule_id"] for a in alerts})
                tx_amounts = {a["tx_id"]: float(a["amount"] or 0.0) for a in alerts}
                flagged_volume = round(sum(tx_amounts.values()), 2)
                last_alert_at = alerts[-1]["created_at"] if alerts else case_row["updated_at"]

                if typology and typology not in typologies:
                    continue
                if search:
                    term = search.strip().lower()
                    if (
                        term not in case_row["case_id"].lower()
                        and term not in case_row["customer_id"].lower()
                    ):
                        continue

                enriched.append(
                    {
                        **case_row,
                        "alert_count": len(alerts),
                        "flagged_volume": flagged_volume,
                        "typologies": typologies,
                        "last_alert_at": last_alert_at,
                    }
                )
            return {"cases": enriched}

    @app.get("/cases/{case_id}")
    def get_case(case_id: str) -> dict[str, Any]:
        """Return full case dossier with parsed alert evidence and customer ledger."""
        with get_conn() as conn:
            detail = get_case_detail(conn, case_id)
            if detail is None:
                raise HTTPException(status_code=404, detail=f"case not found: {case_id}")

            parsed_alerts = []
            contributing_map: dict[str, str] = {}
            for alert in detail["alerts"]:
                evidence = json.loads(alert["evidence_json"])
                for cid in evidence.get("contributing_tx_ids", []):
                    contributing_map.setdefault(cid, alert["rule_id"])
                parsed_alerts.append({**alert, "evidence": evidence})

            cust_tx_rows = conn.execute(
                """
                SELECT * FROM transactions
                WHERE customer_id = ?
                ORDER BY timestamp DESC, tx_id DESC
                """,
                (detail["customer_id"],),
            ).fetchall()
            customer_transactions = [
                {
                    **dict(tx),
                    "connected_rule": contributing_map.get(tx["tx_id"]),
                }
                for tx in cust_tx_rows
            ]
            return {
                **detail,
                "alerts": parsed_alerts,
                "customer_transactions": customer_transactions,
            }

    @app.patch("/cases/{case_id}")
    def patch_case(case_id: str, body: CasePatchRequest) -> dict[str, Any]:
        """Update case workflow fields with lifecycle validation."""
        with get_conn() as conn:
            try:
                return update_case(
                    conn,
                    case_id=case_id,
                    status=body.status,
                    assignee=body.assignee,
                    disposition=body.disposition,
                    notes=body.notes,
                )
            except ValueError as exc:
                msg = str(exc)
                code = 404 if "not found" in msg.lower() else 400
                raise HTTPException(status_code=code, detail=msg) from exc

    @app.post("/backtest")
    def backtest(body: BacktestRequest) -> dict[str, Any]:
        """Run non-mutating in-memory backtest against candidate YAML rules."""
        try:
            parsed = yaml.safe_load(body.rules_yaml)
            if not isinstance(parsed, dict) or "rules" not in parsed:
                raise ValueError("rules_yaml must contain a top-level 'rules' list")
            with get_conn() as conn:
                result = backtest_ruleset(conn, parsed["rules"])
            return {
                "ruleset_hash": result["ruleset_hash"],
                "alerts_matched": result["total_alerts"],
                "by_rule": result["alerts_by_rule"],
            }
        except (yaml.YAMLError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _run_ingest_flow(
        conn: sqlite3.Connection, rows: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Ingest transactions, evaluate rules, route cases, and update ingest_runs."""
        ruleset = load_ruleset(rules_target)
        ingest_summary = ingest_batch(conn, rows)
        alerts = evaluate_transactions(conn, ruleset)
        case_summary = route_alerts_to_cases(conn)
        conn.execute(
            """
            UPDATE ingest_runs
            SET alerts_created = ?, cases_opened = ?
            WHERE run_id = ?
            """,
            (len(alerts), case_summary["cases_opened"], ingest_summary["run_id"]),
        )
        conn.commit()
        return {
            **ingest_summary,
            "alerts_created": len(alerts),
            "cases_opened": case_summary["cases_opened"],
            "alerts_linked": case_summary["alerts_linked"],
            "overview": _build_overview(conn, rules_target),
        }

    @app.post("/ingest")
    def ingest_custom(body: IngestRequest) -> dict[str, Any]:
        """Ingest a custom JSON transaction array and evaluate active rules."""
        with get_conn() as conn:
            return _run_ingest_flow(conn, body.transactions)

    @app.post("/ingest/synthetic")
    def ingest_synthetic(body: SyntheticIngestRequest) -> dict[str, Any]:
        """Generate a synthetic transaction batch and run the full AML pipeline."""
        batch = generate_dataset(total_rows=body.total_rows, seed=body.seed)
        with get_conn() as conn:
            return _run_ingest_flow(conn, batch)

    return app


app = create_app()
