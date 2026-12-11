"""Run the end-to-end AML monitoring pipeline on synthetic data."""

import argparse
import json
from pathlib import Path
from typing import Any
from cases import route_alerts_to_cases
from db import get_connection, init_db
from engine import evaluate_transactions
from generate_data import generate_dataset
from normalize import ingest_batch
from ruleset import load_ruleset


def run_pipeline(
    db_path: str | Path = "aml.db",
    rules_path: str | Path = "rules.yaml",
    total_rows: int = 5000,
    seed: int = 42,
) -> dict[str, Any]:
    """Initialize DB, ingest synthetic transactions, evaluate rules, and route cases."""
    conn = get_connection(db_path)
    init_db(conn)
    ruleset = load_ruleset(rules_path)
    batch = generate_dataset(total_rows=total_rows, seed=seed)

    ingest_summary = ingest_batch(conn, batch)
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
    conn.close()

    return {
        **ingest_summary,
        "ruleset_hash": ruleset["ruleset_hash"],
        "alerts_created": len(alerts),
        "cases_opened": case_summary["cases_opened"],
        "alerts_linked": case_summary["alerts_linked"],
    }


def main() -> None:
    """Parse CLI arguments and run the AML pipeline or start the web server."""
    parser = argparse.ArgumentParser(description="Run the AML Transaction Monitoring Engine.")
    parser.add_argument("--db", default="aml.db", help="SQLite database path.")
    parser.add_argument("--rules", default="rules.yaml", help="YAML ruleset path.")
    parser.add_argument("--rows", type=int, default=5000, help="Synthetic batch size.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    parser.add_argument("--serve", action="store_true", help="Run tests, seed DB, and start FastAPI.")
    args = parser.parse_args()

    summary = run_pipeline(
        db_path=args.db,
        rules_path=args.rules,
        total_rows=args.rows,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))

    if args.serve:
        import subprocess
        import sys
        import uvicorn

        subprocess.run([sys.executable, "-m", "pytest", "-v"], check=True)
        uvicorn.run("api:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
