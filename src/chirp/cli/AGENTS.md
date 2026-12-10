<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: cli
Keep commands, flags, diagnostics, freeze, migrations, and generated projects aligned with framework reality.
## Protects
- CLI commands, checks, resolution, and generated project defaults retain focused coverage. `uv run pytest tests/cli tests/test_cli.py tests/test_cli_check.py tests/test_cli_new.py tests/test_cli_resolve.py -q` (`cli-suite`)
## Guardrails
- Every documented flag traces to parser implementation.
- Scaffolds boot and teach current secure return-type patterns.
- Generated output changes originate in templates.
## Owns
- **tests:** `tests/cli/`, `tests/test_cli.py`, `tests/test_cli_new.py`
- **code:** `src/chirp/cli/`, `src/chirp/freeze.py`
- **docs:** `README.md`
