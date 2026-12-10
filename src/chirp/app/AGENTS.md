<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: app
Guard the boundary where setup-time mutation becomes immutable runtime truth.
## Protects
- Registration, freeze, mounting, runtime publication, and URL generation retain lifecycle coverage. `uv run pytest tests/test_app tests/test_app_bind_config.py tests/test_mount_app.py tests/test_url_for.py -q` (`app-lifecycle`)
- Free-threaded freeze publishes complete runtime state under an explicit lock boundary. src/chirp/app/__init__.py · `_freeze_lock`
## Guardrails
- Freeze publishes a complete runtime state under the free-threaded lifecycle boundary.
- Registration after freeze and serving a consumed mounted app fail loud.
- Do not add runtime mutation escape hatches or let checks observe half-published state.
## Owns
- **tests:** `tests/test_app/`, `tests/test_mount_app.py`, `tests/test_url_for.py`
- **code:** `src/chirp/app/`
- **docs:** `docs/routing/mounting.md`, `docs/rfcs/005-mount-app.md`
