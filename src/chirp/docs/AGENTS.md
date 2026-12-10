<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: docs_tooling
Keep the built-in docs plugin, autodoc, search metadata, frontmatter, and docs checks typed and reproducible.
## Protects
- Docs collection, autodoc, tools, frontmatter, links, and search formats remain deterministic and tested. `uv run pytest tests/docs tests/test_search_index_v2.py tests/test_search_js_v2.py -q` (`docs-tooling`)
## Guardrails
- Autodoc reflects registered state and docstrings rather than invented API.
- Search metadata ordering is deterministic.
## Owns
- **tests:** `tests/docs/`, `tests/test_search_index_v2.py`
- **code:** `src/chirp/docs/`
- **docs:** `site/content/docs/quality/docs-plugin/`
