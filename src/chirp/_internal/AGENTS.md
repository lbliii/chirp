<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: internal
Keep shared ASGI shapes, invocation plans, context propagation, kwargs resolution, and multimap protocols private and behaviorally stable.
## Protects
- Private ASGI, invocation-plan, kwargs, context, and multimap helpers retain focused behavioral coverage. `uv run pytest tests/test_asgi.py tests/test_invoke_plan.py tests/test_headers.py -q` (`internal-suite`)
## Guardrails
- Internal helpers do not become convenience public exports.
- Invocation compilation preserves sync, async, dependency, and request-context semantics.
## Owns
- **tests:** `tests/test_asgi.py`, `tests/test_invoke_plan.py`, `tests/test_headers.py`
- **code:** `src/chirp/_internal/`
