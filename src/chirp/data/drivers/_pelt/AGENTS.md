<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: pelt
Preserve the pure-Python, libpq-free, free-threading-native PostgreSQL wire driver and its sans-I/O seam.
## Protects
- Pelt framing, messages, codecs, protocol, connection, and pool behavior retain focused coverage. `uv run pytest tests/test_pelt -q` (`pelt-suite`)
- Framing returns a parsed message and length, incomplete input, or ProtocolError for malformed input. src/chirp/data/drivers/_pelt/_framing.py · `def parse_message`
## Guardrails
- Sans-I/O modules touch no socket or anyio.
- Framing returns a message/length, incomplete input, or ProtocolError—never arbitrary failure.
- Never hold a lock across await or I/O.
- Pool and connection signatures remain compatible with Chirp's Database facade.
## Owns
- **tests:** `tests/test_pelt/`
- **code:** `src/chirp/data/drivers/_pelt/`
- **docs:** `tests/docs/test_pelt_conformance_contract.py`
