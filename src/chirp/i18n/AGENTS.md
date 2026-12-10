<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: i18n
Keep locale detection, catalogs, formatting, middleware, and template helpers optional and request-isolated.
## Protects
- Catalog, locale detection, middleware, formatting, and missing-key contracts retain request-scoped behavior. `uv run pytest tests/test_i18n.py tests/contracts/test_i18n_keys.py -q` (`i18n-suite`)
## Guardrails
- Current locale never lives in a mutable global.
- ICU/gettext remains deferred; richer formatting uses the documented babel-alongside pattern.
## Owns
- **tests:** `tests/test_i18n.py`, `tests/contracts/test_i18n_keys.py`
- **code:** `src/chirp/i18n/`
- **docs:** `site/content/`
