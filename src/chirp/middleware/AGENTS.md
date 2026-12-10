<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: middleware
Guard middleware order, request isolation, streaming compatibility, and secure defaults.
## Protects
- Security, session, CSRF, CORS, host, static, and response middleware retain safe ordering and defaults. `uv run pytest tests/test_cors.py tests/test_csrf.py tests/test_sessions.py tests/test_allowed_hosts.py tests/test_static.py tests/test_security_headers.py -q` (`middleware-suite`)
## Guardrails
- CSP relaxations remain narrowly scoped; script-src never gains unsafe-inline.
- Static files reject path and symlink traversal.
- Middleware does not buffer SSE or streaming HTML by accident.
## Owns
- **tests:** `tests/test_csrf.py`, `tests/test_sessions.py`, `tests/test_static.py`, `tests/test_security_headers.py`
- **code:** `src/chirp/middleware/`
- **docs:** `docs/deployment/production.md`
