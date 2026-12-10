<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: cache
Keep performance from becoming stale, cross-user, cross-app, or wrong-render-intent HTML.
## Protects
- Cache backends and middleware preserve render, auth, route, query, and app-instance variance. `uv run pytest tests/test_cache.py tests/contracts/test_cache_middleware_e2e.py -q` (`cache-suite`)
## Guardrails
- Cache keys include htmx/full-page, auth/session, route, query, and configured vary inputs.
- Redis stays optional and missing-extra failures are actionable.
## Owns
- **tests:** `tests/test_cache.py`, `tests/contracts/test_cache_middleware_e2e.py`
- **code:** `src/chirp/cache/`
- **docs:** `README.md`
