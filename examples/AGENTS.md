<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: examples
Keep examples executable, offline-testable, dependency-complete, safe to copy, and aligned with scaffolds and public return types.
## Protects
- Examples remain executable documentation under the default offline pytest collection. `uv run pytest examples -q` (`examples-suite`)
## Guardrails
- Standalone examples own their templates and static assets.
- Flagship examples teach through running code and keep comments within the documented budget.
- Good-first-issue work remains reserved for external contributors.
- Do not hide optional dependencies or commit secrets and private endpoints.
## Owns
- **tests:** `examples/`
- **code:** `examples/`
- **docs:** `examples/**/README.md`
