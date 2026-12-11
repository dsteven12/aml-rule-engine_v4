# AML Rule Engine (v4)

Day-of AML Transaction Monitoring Engine built incrementally with `aml-guided-build`.

## File Map

| File | Purpose |
| :--- | :--- |
| `.gitignore` | Ignores Python caches, SQLite databases, and virtual environments |
| `AGENTS.md` | Agent routing table for repository navigation |
| `CONTEXT.md` | Module boundaries and data contracts |
| `README.md` | Project goal, file map, and run/test commands |
| `pytest.ini` | Adds repository root to `pythonpath` for `pytest` |
| `db.py` | Creates the 5-table SQLite schema and connections |
| `normalize.py` | Normalizes timestamps to UTC and quarantines bad rows |
| `rules.yaml` | Declarative AML rule definitions and operator legend |
| `ruleset.py` | Loads, validates, and hashes `rules.yaml` with SHA-256 |
| `engine.py` | Evaluates rolling windows, writes `evidence_json`, and backtests in memory |
| `cases.py` | Groups active alerts into customer cases and manages dispositions |
| `generate_data.py` | Generates deterministic 5,000-row synthetic AML batches |
| `run_all.py` | Runs the end-to-end pipeline and optionally serves FastAPI (`--serve`) |
| `api.py` | FastAPI REST endpoints and static console server |
| `static/index.html` | Single-file BSA Analyst Console UI |

## Commands

```powershell
pytest -v
python run_all.py
python run_all.py --serve
```
