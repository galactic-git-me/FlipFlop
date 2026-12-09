# Data router

- `flipflop-api/data/` — runtime and imported backend data. Generated file-backed caches live in the ignored `runtime-state/` subdirectory; legacy cache files are copied there on first startup and left intact for recovery.
- `flipflop-api/alembic/` and `flipflop-api/migrations/` — schema migration history.
- `flipflop-api/app/models/` and `flipflop-api/app/schemas/` — persistence and API data contracts.
- `flipflop.db` — root local database artifact; inspect schema before using it.
- `flipflop-*.csv` and `*.xlsx` — catalogue and component exports used for reconciliation and analysis.
- `extract_*.py` and `validate_*.py` — catalogue extraction and validation utilities.
