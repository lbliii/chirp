<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: server
Preserve typed return intent from handler output through ASGI, htmx negotiation, sync handling, and bytes on the wire.
## Protects
- Typed return values retain htmx, sync, streaming, SSE, response, and error negotiation semantics. `uv run pytest tests/test_negotiation tests/test_response.py tests/test_sync_handler.py tests/test_sse_integration.py -q` (`server-suite`)
- Composition responses preserve render intent and vary on HX-Request where required. src/chirp/server/negotiation.py · `HX-Request`
## Guardrails
- Dispatch order is user-visible.
- SSE and streaming HTML stay unbuffered and distinct.
- Debug internals never leak in production.
## Owns
- **tests:** `tests/test_negotiation/`, `tests/test_sync_handler.py`, `tests/test_sse_integration.py`
- **code:** `src/chirp/server/`
- **docs:** `docs/error-handling.md`, `docs/devtools.md`
