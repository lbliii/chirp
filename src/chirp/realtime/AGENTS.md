<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: realtime
Keep post-load SSE updates reliable, correctly framed, bounded on errors, and cleaned up on disconnect.
## Protects
- SSE parsing, event formatting, streaming integration, macros, and startup contracts remain aligned. `uv run pytest tests/test_sse_parser.py tests/test_sse_integration.py tests/test_sse_macros.py tests/contracts/test_sse.py -q` (`realtime-suite`)
## Guardrails
- EventStream is post-load SSE, not initial Stream or Suspense rendering.
- One event failure does not silently kill a long-lived stream.
## Owns
- **tests:** `tests/test_sse_parser.py`, `tests/test_sse_integration.py`, `tests/contracts/test_sse.py`
- **code:** `src/chirp/realtime/`
- **docs:** `docs/realtime-production.md`
