<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: http
Keep request, response, headers, cookies, forms, query, and sync primitives typed and predictable.
## Protects
- Request, response, header, cookie, form, and sync primitives preserve public behavior. `uv run pytest tests/test_request.py tests/test_response.py tests/test_headers.py tests/test_cookies.py tests/test_forms.py tests/test_sync_request.py -q` (`http-suite`)
## Guardrails
- Repeated headers such as Set-Cookie never collapse through convenience mappings.
- Multipart parsing remains behind the forms extra.
## Owns
- **tests:** `tests/test_request.py`, `tests/test_response.py`, `tests/test_forms.py`
- **code:** `src/chirp/http/`
- **docs:** `docs/public-api.md`
