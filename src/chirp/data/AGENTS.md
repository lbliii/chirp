<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: data
Keep typed data helpers, parameterized queries, deterministic schema diffs, migrations, and pools useful without becoming an ORM.
## Protects
- Database, query, schema, migration, pagination, and mapping helpers retain deterministic typed behavior. `uv run pytest tests/test_data.py tests/test_query.py tests/test_query_builder.py tests/test_schema.py tests/test_pagination.py -q` (`data-suite`)
## Guardrails
- Postgres support and drivers remain optional.
- Generated migrations remain deterministic and reviewable.
- Shared pools have explicit concurrency boundaries.
## Owns
- **tests:** `tests/test_data.py`, `tests/test_query.py`, `tests/test_schema.py`
- **code:** `src/chirp/data/`
- **docs:** `docs/deployment/railway.md`
