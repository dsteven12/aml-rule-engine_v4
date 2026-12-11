"""Load, validate, and hash declarative AML rulesets."""

import hashlib
import json
from pathlib import Path
from typing import Any
import yaml

VALID_OPERATORS = frozenset({"gt", "gte", "lt", "lte", "eq", "neq", "in", "not_in"})
VALID_LOGIC = frozenset({"ALL", "ANY"})
VALID_MODES = frozenset({"ACTIVE", "SHADOW"})
VALID_SEVERITIES = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})


def _normalize_rule(raw_rule: dict[str, Any]) -> dict[str, Any]:
    """Apply defaults and validate one rule dictionary."""
    if not isinstance(raw_rule, dict):
        raise ValueError("each rule must be a mapping")

    rule_id = raw_rule.get("rule_id")
    if not isinstance(rule_id, str) or not rule_id.strip():
        raise ValueError("rule_id must be a non-empty string")

    name = raw_rule.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"rule {rule_id} must have a non-empty name")

    severity = str(raw_rule.get("severity", "")).upper()
    if severity not in VALID_SEVERITIES:
        raise ValueError(f"rule {rule_id} has invalid severity: {severity!r}")

    logic = str(raw_rule.get("logic", "ALL")).upper()
    if logic not in VALID_LOGIC:
        raise ValueError(f"rule {rule_id} has invalid logic: {logic!r}")

    mode = str(raw_rule.get("mode", "ACTIVE")).upper()
    if mode not in VALID_MODES:
        raise ValueError(f"rule {rule_id} has invalid mode: {mode!r}")

    enabled = raw_rule.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError(f"rule {rule_id} enabled flag must be a boolean")

    conditions = raw_rule.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise ValueError(f"rule {rule_id} must define at least one condition")

    normalized_conditions = []
    for cond in conditions:
        if not isinstance(cond, dict):
            raise ValueError(f"rule {rule_id} condition must be a mapping")
        field = cond.get("field")
        op = cond.get("op")
        if not isinstance(field, str) or not field.strip():
            raise ValueError(f"rule {rule_id} condition requires a field name")
        if op not in VALID_OPERATORS:
            raise ValueError(f"rule {rule_id} has unsupported operator: {op!r}")
        if "value" not in cond:
            raise ValueError(f"rule {rule_id} condition on {field} requires a value")
        normalized_conditions.append(
            {"field": field.strip(), "op": op, "value": cond["value"]}
        )

    normalized: dict[str, Any] = {
        "rule_id": rule_id.strip(),
        "name": name.strip(),
        "severity": severity,
        "enabled": enabled,
        "mode": mode,
        "logic": logic,
        "conditions": normalized_conditions,
    }
    if "window_days" in raw_rule and raw_rule["window_days"] is not None:
        normalized["window_days"] = int(raw_rule["window_days"])
    if "window_hours" in raw_rule and raw_rule["window_hours"] is not None:
        normalized["window_hours"] = int(raw_rule["window_hours"])
    if "short_window_hours" in raw_rule and raw_rule["short_window_hours"] is not None:
        normalized["short_window_hours"] = int(raw_rule["short_window_hours"])
    if "baseline_days" in raw_rule and raw_rule["baseline_days"] is not None:
        normalized["baseline_days"] = int(raw_rule["baseline_days"])
    if "aggregate_filters" in raw_rule and raw_rule["aggregate_filters"] is not None:
        normalized["aggregate_filters"] = dict(raw_rule["aggregate_filters"])
    return normalized


def validate_ruleset(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate a list of rules and return normalized rule dictionaries."""
    if not isinstance(rules, list) or not rules:
        raise ValueError("ruleset must contain at least one rule")

    normalized_rules: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw_rule in rules:
        rule = _normalize_rule(raw_rule)
        if rule["rule_id"] in seen_ids:
            raise ValueError(f"duplicate rule_id: {rule['rule_id']}")
        seen_ids.add(rule["rule_id"])
        normalized_rules.append(rule)
    return normalized_rules


def compute_ruleset_hash(rules: list[dict[str, Any]]) -> str:
    """Return the canonical SHA-256 hex digest of the validated ruleset."""
    normalized = validate_ruleset(rules)
    canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_ruleset(path: str | Path = "rules.yaml") -> dict[str, Any]:
    """Load, validate, and hash a YAML ruleset file."""
    content = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(content)
    if not isinstance(data, dict) or "rules" not in data:
        raise ValueError("rules.yaml must contain a top-level 'rules' list")

    rules = validate_ruleset(data["rules"])
    return {
        "rules": rules,
        "ruleset_hash": compute_ruleset_hash(rules),
    }
