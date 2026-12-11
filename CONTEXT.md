# CONTEXT.md

Module boundaries and data contracts for `aml-rule-engine_v4`.

## Implemented Core Contracts

- `db.py`: Creates `transactions`, `quarantined_transactions`, `cases`, `alerts`, and `ingest_runs`.
- `normalize.py`: Validates required fields, converts timestamps to UTC `+00:00`, enforces `amount > 0`, and quarantines invalid rows.
- `ruleset.py` & `rules.yaml`: Validates declarative rules (`ALL`/`ANY`, `ACTIVE`/`SHADOW`, `enabled`) and computes canonical SHA-256 `ruleset_hash`.
- `engine.py`: Evaluates `[T - window_days, T]` rolling aggregates, `dormancy_days`, and `baseline_ratio`, writes `evidence_json`, and runs `:memory:` backtests.
- `cases.py`: Groups `ACTIVE` alerts by `customer_id` into `OPEN`/`IN_REVIEW` cases without reopening `CLOSED` cases, and enforces closing dispositions.
- `api.py` & `static/index.html`: Serves the BSA Analyst Console and REST endpoints (`/overview`, `/cases`, `/quarantine`, `/rules`, `/backtest`, `/ingest`).
