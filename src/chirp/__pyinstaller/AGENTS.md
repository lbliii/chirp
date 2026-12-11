<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: pyinstaller_hook
Keep Chirp's frozen-app hook derived from the installed package.
## Guardrails
- Collect Chirp with PyInstaller's helpers. Do not hand-list Chirp modules.
## Owns
- **tests:** `desktop/tests/test_build_plan.py`
- **code:** `src/chirp/__pyinstaller/`
- **docs:** `docs/public-api.md`
