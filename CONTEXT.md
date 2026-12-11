# CONTEXT.md

Module boundaries and data contracts for `aml-rule-engine_v4`.

## Implemented Core Contracts

- `db.py`: Creates `transactions`, `quarantined_transactions`, `cases`, `alerts`, and `ingest_runs`.
- `normalize.py`: Validates required fields, converts timestamps to UTC `+00:00`, enforces `amount > 0`, and quarantines invalid rows.

## Planned Core Contracts

- `rules.yaml`: Rule definitions with SHA-256 versioning.
- `evidence_json`: Audit-proof alert evidence payloads.
- `cases`: Case lifecycle state and `case_policy.yaml` rules.
