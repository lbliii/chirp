<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: skill
Keep signed skill envelopes verifiable, provisional, and negotiated as typed return values without a parallel JSON API layer.
## Protects
- Signed Envelope round-trips through negotiate and rejects tampered payloads. `uv run pytest tests/test_skill -q` (`skill-suite`)
## Guardrails
- Envelope remains a frozen slotted return type with structural negotiate dispatch.
- Ed25519 signatures cover all metadata; tampering fails closed.
- chirp.skill stays a provisional submodule API (not re-exported from top-level chirp).
## Owns
- **tests:** `tests/test_skill/`
- **code:** `src/chirp/skill/`
- **docs:** `docs/public-api.md`
