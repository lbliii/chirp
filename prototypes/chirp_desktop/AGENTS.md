<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->

# Steward: chirp_desktop

Keep the macOS desktop prototype buildable from an editable install and releasable as a signed, notarized app.

Ordinary work: use this map directly with the root map and run only affected checks.
Do not open `.stewards/PROTOCOL.md` or `.stewards/manifest.toml` unless the task is an explicit review/audit or steward-network maintenance.

## Protects

| Invariant | Sev | Backing | Proof / anchor |
| --- | --- | --- | --- |
| macOS desktop releases sign with the documented Developer ID identity and notarize only when the release secrets are present. | P1 | manual | prototypes/chirp_desktop/RELEASING.md · `Developer ID Application: Lawrence Lane (P7MTH6R43K)` |

## Guardrails

- PyInstaller plans pass the chirp_desktop source tree and collect its submodules so a PEP 660 editable install is frozen.
- Signing, notarization, the Developer ID identity, and secret names live in prototypes/chirp_desktop/RELEASING.md. Do not copy secret values into the repo.

## Edges

- packages → **examples** (Ollama chat window)

## Owns

- **code:** `prototypes/chirp_desktop/`
- **tests:** `prototypes/chirp_desktop/tests/`
- **docs:** `prototypes/chirp_desktop/README.md`, `prototypes/chirp_desktop/RELEASING.md`
