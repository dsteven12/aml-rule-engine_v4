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

## Commands

```powershell
pytest -v
```
