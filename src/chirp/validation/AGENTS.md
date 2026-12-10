<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: validation
Keep form validation typed, unsurprising, and capable of returning useful 422 fragments without losing input.
## Protects
- Validation and form behavior distinguish missing, malformed, repeated, empty, and valid falsy values. `uv run pytest tests/test_validation.py tests/test_forms.py tests/contracts/test_forms.py -q` (`validation-suite`)
## Guardrails
- Falsy valid values are not treated as missing.
- Rules reuse HTTP form binding rather than parsing requests independently.
## Owns
- **tests:** `tests/test_validation.py`, `tests/test_forms.py`, `tests/contracts/test_forms.py`
- **code:** `src/chirp/validation/`
- **docs:** `docs/forms-production.md`
