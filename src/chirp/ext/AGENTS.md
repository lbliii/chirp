<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: ext
Keep optional adapters separate from core Chirp.
## Protects
- Scaffolds and imports stay independent of installed UI packages. `uv run pytest tests/test_ui_retirement.py tests/test_app_boundary.py -q` (`extension-suite`)
## Guardrails
- Extension imports remain lazy or guarded.
- Applications own styles, scripts and template registration.
## Owns
- **tests:** `tests/test_ui_retirement.py`, `tests/test_app_boundary.py`
- **code:** `src/chirp/ext/`
- **docs:** `docs/rfcs/001-component-filter-contract.md`
