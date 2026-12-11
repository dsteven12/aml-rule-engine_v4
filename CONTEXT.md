# CONTEXT.md

Module boundaries and data contracts for `aml-rule-engine_v4`.

## Planned Core Contracts

- `transactions`: Normalized UTC transaction records and quarantine records.
- `rules.yaml`: Rule definitions with SHA-256 versioning.
- `evidence_json`: Audit-proof alert evidence payloads.
- `cases`: Case lifecycle state and `case_policy.yaml` rules.
