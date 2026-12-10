<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: chirp_desktop
Keep the macOS desktop prototype buildable from an editable install and releasable as a signed, notarized app.
## Protects
- macOS desktop releases sign with the documented Developer ID identity and notarize only when the release secrets are present. prototypes/chirp_desktop/RELEASING.md · `Developer ID Application: Lawrence Lane (P7MTH6R43K)`
## Guardrails
- PyInstaller plans pass the chirp_desktop source tree and collect its submodules so a PEP 660 editable install is frozen.
- Signing, notarization, the Developer ID identity, and secret names live in prototypes/chirp_desktop/RELEASING.md. Do not copy secret values into the repo.
## Owns
- **tests:** `prototypes/chirp_desktop/tests/`
- **code:** `prototypes/chirp_desktop/`
- **docs:** `prototypes/chirp_desktop/README.md`, `prototypes/chirp_desktop/RELEASING.md`
