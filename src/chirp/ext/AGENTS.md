<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: ext
Keep optional extension adapters useful without making chirp-ui or another integration redefine core Chirp.
## Protects
- chirp-ui remains an optional, versioned bridge with tested runtime and import boundaries. `uv run pytest tests/test_chirpui_boundary.py tests/test_chirpui_compat_ci.py tests/test_chirpui_scaffold_default.py -q` (`extension-suite`)
## Guardrails
- Extension imports remain lazy or guarded.
- The UI extra and generated scaffold currently require chirp-ui>=0.11.2; future floor changes need changelog and scaffold/example proof.
- use_chirp_ui owns its Alpine and nonce-CSP wiring; changing it is a security-default change.
## Owns
- **tests:** `tests/test_chirpui_boundary.py`, `tests/test_chirpui_compat_ci.py`, `tests/test_chirpui_scaffold_default.py`
- **code:** `src/chirp/ext/`
- **docs:** `docs/rfcs/001-component-filter-contract.md`
