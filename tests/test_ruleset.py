import pytest
from ruleset import compute_ruleset_hash, load_ruleset, validate_ruleset


def test_load_ruleset_parses_default_rules_and_computes_deterministic_hash():
    """Verify load_ruleset loads rules.yaml with a stable 64-char SHA-256 hash."""
    ruleset = load_ruleset("rules.yaml")

    assert len(ruleset["rules"]) >= 3
    assert len(ruleset["ruleset_hash"]) == 64
    assert ruleset["ruleset_hash"] == compute_ruleset_hash(ruleset["rules"])
    for rule in ruleset["rules"]:
        assert rule["mode"] in {"ACTIVE", "SHADOW"}
        assert isinstance(rule["enabled"], bool)


def test_compute_ruleset_hash_changes_when_threshold_changes():
    """Verify changing a rule threshold produces a different ruleset_hash."""
    base_rules = [
        {
            "rule_id": "R_HIGH_WIRE",
            "name": "High Value Wire",
            "severity": "HIGH",
            "enabled": True,
            "mode": "ACTIVE",
            "logic": "ALL",
            "conditions": [
                {"field": "tx_type", "op": "eq", "value": "WIRE"},
                {"field": "amount", "op": "gte", "value": 50000},
            ],
        }
    ]
    modified_rules = [
        {
            **base_rules[0],
            "conditions": [
                {"field": "tx_type", "op": "eq", "value": "WIRE"},
                {"field": "amount", "op": "gte", "value": 75000},
            ],
        }
    ]

    assert compute_ruleset_hash(base_rules) != compute_ruleset_hash(modified_rules)


def test_validate_ruleset_rejects_unknown_operator():
    """Verify validate_ruleset raises ValueError for unsupported operators."""
    bad_rules = [
        {
            "rule_id": "R_BAD",
            "name": "Bad Rule",
            "severity": "LOW",
            "logic": "ALL",
            "conditions": [{"field": "amount", "op": "approx", "value": 100}],
        }
    ]

    with pytest.raises(ValueError, match="operator"):
        validate_ruleset(bad_rules)
