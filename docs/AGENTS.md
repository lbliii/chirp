<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: docs
Preserve source-backed architecture, public API, deployment, release, RFC, and migration explanations without presenting plans as shipped behavior.
## Protects
- Public API and published site links remain synchronized with current source. `uv run pytest tests/test_public_api_docs.py tests/docs/test_site_link_drift.py -q` (`docs-drift`)
## Guardrails
- Every public flag, field, name, and compatibility claim traces to code or focused proof.
- Performance, security, and production claims carry evidence and caveats.
## Owns
- **tests:** `tests/test_public_api_docs.py`, `tests/docs/`
- **code:** `docs/`
- **docs:** `docs/`, `README.md`
