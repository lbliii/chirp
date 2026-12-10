<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: markdown
Keep Markdown rendering optional, explicit about safety, and aligned with examples that install the extra.
## Protects
- Markdown rendering and filters remain optional and explicit about dependency and safety behavior. `uv run pytest tests/test_markdown.py -q` (`markdown-suite`)
## Guardrails
- Markdown output never silently bypasses template safety.
- Trusted versus untrusted content assumptions remain documented.
## Owns
- **tests:** `tests/test_markdown.py`
- **code:** `src/chirp/markdown/`
- **docs:** `README.md`
