<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: ai
Keep LLM providers, structured output, and token streaming optional, offline-testable, and hypermedia-native.
## Protects
- AI providers, structured output, approvals, and streaming remain offline-testable optional behavior. `uv run pytest tests/test_ai -q` (`ai-suite`)
## Guardrails
- AI dependencies remain optional and provider absence names the required install or configuration.
- Committed examples contain no keys, private prompts, or internal endpoints.
## Owns
- **tests:** `tests/test_ai/`
- **code:** `src/chirp/ai/`
- **docs:** `examples/standalone/llm_minimal/`
