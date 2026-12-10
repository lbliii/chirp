<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: security
Keep authentication, authorization, audit, password, redirect, and lockout primitives explicit and hard to misuse.
## Protects
- Imperative and declarative auth gates preserve canonical denial behavior and audit payload parity. `uv run pytest tests/test_auth.py tests/test_auth_parity.py tests/test_auth_rate_limit.py tests/test_auth_scopes.py tests/test_passwords.py tests/test_safe_url.py tests/test_security_audit.py -q` (`security-suite`)
- All supported auth styles delegate to one enforce_auth implementation. src/chirp/security/auth_core.py · `def enforce_auth`
- Unauthenticated auth denial emits the canonical auth.require.unauthenticated event. src/chirp/security/auth_core.py · `auth.require.unauthenticated`
## Guardrails
- Imperative decorators and declarative RouteMeta.auth delegate to one enforce_auth gate and preserve canonical audit payloads.
- Unregistered named policy is misconfiguration: raise LookupError, emit no denial event.
- Unauthenticated emits auth.require.unauthenticated with {}; permission denial emits authz.permission.denied with sorted missing names, or reason=missing_permissions_protocol plus sorted missing names.
## Owns
- **tests:** `tests/test_auth.py`, `tests/test_auth_parity.py`, `tests/test_safe_url.py`, `tests/test_security_audit.py`
- **code:** `src/chirp/security/`, `src/chirp/middleware/auth.py`
- **docs:** `docs/deployment/production.md`, `examples/standalone/auth/`
