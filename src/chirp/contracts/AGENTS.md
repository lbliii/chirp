<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: contracts
Make broken hypermedia, route, security, form, and extension wiring fail at startup through actionable app.check() issues.
## Protects
- Contract rules retain real-app coverage across routes, templates, OOB, Suspense, SSE, forms, security, and extensions. `uv run pytest tests/contracts -q` (`contract-suite`)
- Contract severities, issues, coverage, and results remain typed public behavior. src/chirp/contracts/types.py · `class Severity`
## Guardrails
- Severity, category, coverage, message, and location are product behavior.
- Checks use stable frozen snapshots and the HypermediaProgram rather than rescanning independent truth.
- Do not become a preference linter, emit warnings users learn to ignore, or silently change severity.
## Owns
- **tests:** `tests/contracts/`
- **code:** `src/chirp/contracts/`
- **docs:** `docs/hypermedia-footguns.md`, `site/content/docs/quality/contracts-debugging/`
