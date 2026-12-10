<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: pages
Keep filesystem route, context, action, section, shell, layout, and reactive conventions executable and safe.
## Protects
- Filesystem discovery, route-directory conventions, shell composition, and page contracts remain executable. `uv run pytest tests/test_page_resolve.py tests/test_page_discovery_names.py tests/test_route_directory_contract_e2e.py tests/contracts/test_page_shell.py -q` (`pages-suite`)
## Guardrails
- Shell targets remain narrow and missing regions fail loud.
- Reactive shared state needs deterministic free-threaded race proof.
## Owns
- **tests:** `tests/test_page_resolve.py`, `tests/test_route_directory_contract_e2e.py`, `tests/contracts/test_page_shell.py`
- **code:** `src/chirp/pages/`
- **docs:** `docs/hypermedia-footguns.md`, `site/content/docs/build-apps/pages-navigation/`
