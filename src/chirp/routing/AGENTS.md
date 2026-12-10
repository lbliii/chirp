<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: routing
Keep path matching, route names, converters, mounting, and URL generation deterministic.
## Protects
- Route parsing, matching, naming, mounting, and URL generation remain deterministic and fail loud on ambiguity. `uv run pytest tests/test_route.py tests/test_router.py tests/test_params.py tests/test_url_for.py tests/test_mount_app.py tests/contracts/test_routes.py -q` (`routing-suite`)
## Guardrails
- Ambiguous syntax, names, or match order fail loud rather than depending on fixture order.
## Owns
- **tests:** `tests/test_route.py`, `tests/test_router.py`, `tests/test_url_for.py`
- **code:** `src/chirp/routing/`, `src/chirp/app/url_for.py`, `src/chirp/app/mount.py`
- **docs:** `docs/routing/`
