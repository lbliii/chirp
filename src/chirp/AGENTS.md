<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: public
Keep the import path app authors memorize small, intentional, lazy, and documented.
## Protects
- Every exported public name is lazy-importable and has one documented maturity classification. `uv run pytest tests/test_lazy_imports.py tests/test_public_api_docs.py -q` (`public-contract`)
- AppConfig validation, environment loading, unknown-variable warnings, and production safety remain covered. `uv run pytest tests/test_config.py -q` (`config-contract`)
- Top-level public exports move together across __all__, _LAZY_IMPORTS, and _API_STATUS. src/chirp/__init__.py · `_LAZY_IMPORTS`
## Guardrails
- New top-level names move together across __all__, _LAZY_IMPORTS, _API_STATUS, public docs, tests, and changelog.
- AppConfig remains frozen and slotted; new fields are public API and require environment-parity review.
- Do not add convenience exports, speculative AppConfig fields, or mandatory dependencies for optional capabilities.
## Owns
- **tests:** `tests/test_lazy_imports.py`, `tests/test_config.py`, `tests/test_public_api_docs.py`
- **code:** `src/chirp/*.py`
- **docs:** `README.md`, `docs/public-api.md`, `docs/release-policy.md`
