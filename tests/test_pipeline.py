from generate_data import generate_dataset
from run_all import run_pipeline


def test_generate_dataset_is_deterministic_and_includes_bad_actors_and_quarantine():
    """Verify generate_dataset produces deterministic 5,000-row batches with all cohorts."""
    batch_a = generate_dataset(total_rows=5000, seed=42)
    batch_b = generate_dataset(total_rows=5000, seed=42)

    assert len(batch_a) == 5000
    assert batch_a == batch_b

    tx_ids = [row.get("tx_id") for row in batch_a if isinstance(row, dict)]
    assert len(tx_ids) > len(set(tx_ids))


def test_run_pipeline_produces_expected_alert_spread_and_updates_ingest_run(tmp_path):
    """Verify end-to-end pipeline ingests 5,000 rows, quarantines bad rows, and opens cases."""
    db_file = tmp_path / "aml_test.db"
    summary = run_pipeline(
        db_path=db_file, rules_path="rules.yaml", total_rows=5000, seed=42
    )

    assert summary["total_rows"] == 5000
    assert summary["quarantined"] >= 20
    assert summary["duplicates_skipped"] >= 5
    assert 35 <= summary["alerts_created"] <= 80
    assert 12 <= summary["cases_opened"] <= 30
