<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: tools
Keep MCP tool schema, registry, handler, and events typed, deterministic, frozen with the app, and safe to expose.
## Protects
- Tool schemas, registry freeze, events, handler, client, and approvals remain typed and deterministic. `uv run pytest tests/test_tools -q` (`tools-suite`)
## Guardrails
- Schema fields trace to annotations, defaults, and docstrings.
- Protocol failures are shaped and actionable rather than vague 500s.
## Owns
- **tests:** `tests/test_tools/`
- **code:** `src/chirp/tools/`
- **docs:** `README.md`
