<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: contract_tests
Prove app.check() catches realistic broken routes, templates, OOB, Suspense, SSE, forms, shells, accessibility, and production safety.
## Protects
- Realistic broken apps prove issue severity, category, location, and actionable guidance through app.check(). `uv run pytest tests/contracts -q` (`contract-suite`)
## Guardrails
- Issue assertions protect category, severity, affected surface, and actionable next step.
- Fixtures model apps users could write and use TestClient or app.check().
## Owns
- **tests:** `tests/contracts/`
- **code:** `tests/contracts/`
- **docs:** `docs/hypermedia-footguns.md`
