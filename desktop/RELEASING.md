# Releasing Perch

This is the macOS release path for Perch. It is not a `bengal-chirp`
release. The workflow builds **Chirp Ollama Chat** and
**Chirp CSV Inspector** on a GitHub-hosted `macos-15` Apple Silicon runner
with free-threaded CPython 3.14t, then signs and notarizes them when the
secrets below are present.

Workflow: [`.github/workflows/desktop-macos.yml`](../../.github/workflows/desktop-macos.yml).
Helper: [`script/macos_release.sh`](script/macos_release.sh).

## Identity

| | |
| --- | --- |
| Signing identity | `Developer ID Application: Lawrence Lane (P7MTH6R43K)` |
| Team ID | `P7MTH6R43K` |
| Certificate expires | 2028-01-05 |

The workflow refuses to sign with any other Developer ID identity.

## Where the cert and API key live

On Lawrence's Mac mini, the Developer ID certificate (exported `.p12`, with
its private key) and the App Store Connect API key (`.p8`) are in
`~/.lbeezr-signing`.

That Mac also has a `notarytool` keychain profile named `chirp-notary`,
created from the same API key. A local release is:

```sh
IDENTITY="Developer ID Application: Lawrence Lane (P7MTH6R43K)"
ENTITLEMENTS=desktop/entitlements.plist

# Sign nested Mach-O files deepest-first with the same identity, hardened
# runtime, and a timestamp, then sign the bundle. `perch build`
# writes dist/<name>.app. The workflow's macos_release.sh does this order.
codesign --sign "$IDENTITY" --options runtime --timestamp \
  --entitlements "$ENTITLEMENTS" \
  "dist/Chirp Ollama Chat.app"

ditto -c -k --keepParent "dist/Chirp Ollama Chat.app" "Chirp Ollama Chat.zip"
xcrun notarytool submit "Chirp Ollama Chat.zip" \
  --keychain-profile chirp-notary \
  --wait
xcrun stapler staple "dist/Chirp Ollama Chat.app"
spctl -a -vv --type exec "dist/Chirp Ollama Chat.app"
ditto -c -k --keepParent "dist/Chirp Ollama Chat.app" "Chirp Ollama Chat.zip"
```

`--options runtime` is the hardened runtime. `--timestamp` is required for
notarization. Repeat for Chirp CSV Inspector. Recreate the profile, if it
is missing, with the `.p8` from `~/.lbeezr-signing`:

```sh
xcrun notarytool store-credentials chirp-notary \
  --key ~/.lbeezr-signing/AuthKey_<KEYID>.p8 \
  --key-id "$APPLE_API_KEY_ID" \
  --issuer "$APPLE_API_ISSUER_ID"
```

## GitHub Actions secrets

Repository secrets on `lbliii/chirp`. No secret values belong in git, issues,
or logs.

| Secret | What it holds |
| --- | --- |
| `MACOS_CERT_P12_BASE64` | Base64 of the Developer ID Application `.p12` (certificate and private key). |
| `MACOS_CERT_PASSWORD` | Password for that `.p12`. |
| `APPLE_API_KEY_ID` | App Store Connect API key id. |
| `APPLE_API_ISSUER_ID` | App Store Connect API issuer id. |
| `APPLE_API_KEY_P8_BASE64` | Base64 of the API key `.p8` downloaded from App Store Connect. |

Create them once:

1. In the Apple Developer account for team `P7MTH6R43K`, create a
   **Developer ID Application** certificate. That is not an Apple Development
   certificate and not a Developer ID Installer certificate.
2. In Keychain Access on the Mac mini, export the certificate **and its
   private key** as a `.p12` into `~/.lbeezr-signing`, with a password.
3. `base64 < certificate.p12` is `MACOS_CERT_P12_BASE64`. The export password
   is `MACOS_CERT_PASSWORD`.
4. In App Store Connect, Users and Access, Integrations, App Store Connect
   API, generate a key with the **Developer** role. Download the `.p8` once
   into `~/.lbeezr-signing`. The key id is `APPLE_API_KEY_ID`. The issuer id
   on that page is `APPLE_API_ISSUER_ID`. `base64 < AuthKey.p8` is
   `APPLE_API_KEY_P8_BASE64`.

If all five secrets are unset, the workflow still builds, ad-hoc signs
(`codesign --sign -`), skips signing and notarization, and uploads the zips
as workflow artifacts. It says so in the log. It does not fail. If some of
the five are set and some are missing, the job fails and names the missing
secret. It never prints a secret value.

## What the signature allows

`entitlements.plist` is applied to the bundle with the hardened runtime.
There is no App Sandbox, so the loopback server and outbound HTTP do not
need network entitlements.

| Entitlement | Why |
| --- | --- |
| `com.apple.security.cs.allow-jit` | WKWebView runs JavaScript. |
| `com.apple.security.cs.allow-unsigned-executable-memory` | The PyInstaller bootloader and pyobjc allocate executable memory. |
| `com.apple.security.cs.disable-library-validation` | The frozen app loads the bundled Python extensions. |

## Cut a release

From a commit that already contains this workflow, on `main`:

```sh
git tag perch-v0.13.0
git push origin perch-v0.13.0
```

Any tag matching `perch-v*` starts the workflow. It builds both apps,
signs them with the identity above, notarizes with
`xcrun notarytool submit --wait`, staples the ticket, checks
`spctl -a -vv`, zips each `.app` with `ditto -c -k --keepParent`, and
attaches the zips to the GitHub Release for that tag. The release is
created when it does not already exist. Tags matching `desktop-v*` do not
start this workflow.

`workflow_dispatch` runs the same build on the branch you select. It signs
and notarizes when the five secrets are present, and uploads workflow
artifacts. It publishes a GitHub Release only when the ref is a `perch-v*`
tag.

Pull requests that change Perch, the CSV inspector, the
Ollama example, or this workflow run the same job. A pull request from this
repository can see the secrets, so that run is signed too. The Release is
still tag-only.

Each app is launched with `--smoke-test` after signing. Ollama uses
`CHIRP_DESKTOP_CHECK=unavailable` because CI has no Ollama server. A smoke
failure is recorded and still fails the job; notarization is attempted first
so the log shows whether Gatekeeper accepted the build.

## Swift host checkout

Sunwell and other macOS apps check out this repository at a `perch-v*` tag
and use `desktop/` as a local Swift package. The library is
`ChirpDesktopHost`. There is no repository-root `Package.swift`, so a remote
SwiftPM dependency is not available yet. The pinned checkout is the build
input:

```swift
.package(path: "../chirp/desktop")
```

`desktop-v*` tags do not publish that host.

## Rotate the certificate

The current Developer ID Application certificate expires on **2028-01-05**.
Replace it before that date. Apps already signed with it keep working.

1. In the Apple Developer account for team `P7MTH6R43K`, create a new
   Developer ID Application certificate. Apple issues a new certificate;
   this one is not renewed in place.
2. On the Mac mini, import it, then export the certificate and private key
   as a new `.p12` in `~/.lbeezr-signing`.
3. Replace GitHub secrets `MACOS_CERT_P12_BASE64` and `MACOS_CERT_PASSWORD`.
4. If the common name is no longer
   `Developer ID Application: Lawrence Lane (P7MTH6R43K)`, update that
   string in this file and in `script/macos_release.sh`. The script will
   not sign until the imported identity matches.

Rotating the API key is separate from the certificate. Create a new App
Store Connect API key with Developer access, replace the `.p8` in
`~/.lbeezr-signing`, store the `chirp-notary` profile again, and replace
`APPLE_API_KEY_ID`, `APPLE_API_ISSUER_ID`, and `APPLE_API_KEY_P8_BASE64`.
