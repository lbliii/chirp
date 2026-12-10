<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: tests
Keep tests as executable bug reports through public paths, with deterministic offline and free-threaded proof.
## Protects
- Chirp's framework tests retain a single exact full-suite entrypoint. `uv run pytest tests -q` (`full-tests`)
## Guardrails
- Escaped bugs gain named regression tests.
- Network-dependent tests are isolated and explicitly marked.
- Coverage remains at least 80 percent for code changes.
## Owns
- **tests:** `tests/`
- **code:** `tests/`
- **docs:** `docs/plan-contract-tests-reliability.md`
