<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: settings
Keep runtime-mutable operator settings explicit, typed, observable, and separate from frozen public AppConfig.
## Protects
- Runtime settings parsing, registration, revision, storage, and change notification remain distinct from AppConfig. `uv run pytest tests/test_settings_registry.py -q` (`settings-suite`)
## Guardrails
- Settings mutation uses the registry/store lifecycle rather than weakening AppConfig immutability.
- File and database stores preserve revision and conflict behavior.
## Owns
- **tests:** `tests/test_settings_registry.py`
- **code:** `src/chirp/settings/`
- **docs:** `docs/`
