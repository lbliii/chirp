<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: chirp_desktop
Keep the supported macOS desktop distribution buildable from an editable install and releasable as a signed app.
## Protects
- The desktop distribution imports only Chirp's public surface. `uv run python scripts/check_desktop_public_imports.py` (`desktop-public-imports`)
- macOS desktop releases sign with the documented Developer ID identity and notarize only when the release secrets are present. desktop/RELEASING.md · `Developer ID Application: Lawrence Lane (P7MTH6R43K)`
## Guardrails
- PyInstaller plans pass the chirp_desktop source tree and take Chirp, Kida, and Pounce collection from each layer's hook.
- Signing, notarization, the Developer ID identity, and secret names live in desktop/RELEASING.md. Do not copy secret values into the repo.
## Owns
- **tests:** `desktop/tests/`
- **code:** `desktop/`
- **docs:** `desktop/README.md`, `desktop/RELEASING.md`
