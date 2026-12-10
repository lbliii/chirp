<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: testing
Keep public TestClient and assertion helpers faithful to real routing, negotiation, middleware, rendering, and SSE behavior.
## Protects
- Public test helpers exercise realistic negotiation, fragments, SSE wiring, and response intent. `uv run pytest tests/test_testing_helpers.py tests/test_sse_testing.py -q` (`testing-suite`)
## Guardrails
- Fragment assertions reject full documents.
- Helpers use public app paths unless their names explicitly promise a lower-level shortcut.
## Owns
- **tests:** `tests/test_testing_helpers.py`, `tests/test_sse_testing.py`
- **code:** `src/chirp/testing/`
- **docs:** `site/content/docs/quality/testing/`
