#!/bin/bash
# Sign, notarize, or ad-hoc sign a Chirp Desktop .app.
# Secrets and the identity are documented in ../RELEASING.md.
# Usage:
#   macos_release.sh decide
#   macos_release.sh keychain-open
#   macos_release.sh sign APP
#   macos_release.sh adhoc APP
#   macos_release.sh keychain-close
#   macos_release.sh notarize APP ZIP
#   macos_release.sh zip APP ZIP
set -euo pipefail

EXPECTED_IDENTITY='Developer ID Application: Lawrence Lane (P7MTH6R43K)'
ENTITLEMENTS="$(cd "$(dirname "$0")/.." && pwd)/entitlements.plist"
STATE="${RUNNER_TEMP:-/tmp}/chirp-desktop-signing"

secret_names() {
  printf '%s\n' \
    MACOS_CERT_P12_BASE64 \
    MACOS_CERT_PASSWORD \
    APPLE_API_KEY_ID \
    APPLE_API_ISSUER_ID \
    APPLE_API_KEY_P8_BASE64
}

decide() {
  local present=0 missing="" name
  for name in $(secret_names); do
    if [[ -n "${!name-}" ]]; then
      present=$((present + 1))
    else
      missing="${missing} ${name}"
    fi
  done
  if [[ "$present" -eq 0 ]]; then
    echo "adhoc"
    echo "::notice::Signing secrets are absent. Building ad-hoc-signed apps and skipping Developer ID signing and notarization." >&2
    return 0
  fi
  if [[ "$present" -ne 5 ]]; then
    echo "Refusing to sign. Some Apple secrets are set and some are missing:${missing}." >&2
    echo "Set all five, or unset all five to upload an ad-hoc build. See prototypes/chirp_desktop/RELEASING.md." >&2
    return 1
  fi
  echo "signed"
  echo "Developer ID signing secrets are present. The apps will be signed, notarized, and stapled." >&2
}

decode_base64() {
  # macOS base64. The secret may contain line breaks.
  /usr/bin/base64 -D >"$2" <<<"$1"
  chmod 600 "$2"
}

keychain_open() {
  mkdir -p "$STATE"
  chmod 700 "$STATE"
  local keychain="$STATE/signing.keychain-db"
  local password
  password="$(openssl rand -base64 32)"
  printf '%s' "$password" >"$STATE/keychain.password"
  chmod 600 "$STATE/keychain.password"
  decode_base64 "$MACOS_CERT_P12_BASE64" "$STATE/cert.p12"
  decode_base64 "$APPLE_API_KEY_P8_BASE64" "$STATE/AuthKey.p8"

  security create-keychain -p "$password" "$keychain"
  security set-keychain-settings -lut 21600 "$keychain"
  security unlock-keychain -p "$password" "$keychain"
  security import "$STATE/cert.p12" -k "$keychain" -P "$MACOS_CERT_PASSWORD" -A -t cert -f pkcs12 -T /usr/bin/codesign -T /usr/bin/security
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$password" "$keychain"

  : >"$STATE/previous-keychains"
  local line
  while IFS= read -r line; do
    line="${line//\"/}"
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    if [[ -n "$line" ]]; then
      printf '%s\n' "$line" >>"$STATE/previous-keychains"
    fi
  done < <(security list-keychains -d user)

  local previous=()
  while IFS= read -r line; do
    previous+=("$line")
  done <"$STATE/previous-keychains"
  if [[ ${#previous[@]} -gt 0 ]]; then
    security list-keychains -d user -s "$keychain" "${previous[@]}"
  else
    security list-keychains -d user -s "$keychain"
  fi
  security default-keychain -s "$keychain"
  printf '%s\n' "$keychain" >"$STATE/keychain.path"

  local found
  found="$(security find-identity -v -p codesigning "$keychain" | sed -n 's/.*"\(Developer ID Application: [^"]*\)"/\1/p')"
  if ! printf '%s\n' "$found" | grep -Fxq "$EXPECTED_IDENTITY"; then
    echo "The temporary keychain has no signing identity named: $EXPECTED_IDENTITY" >&2
    security find-identity -v -p codesigning "$keychain" | sed -E 's/[0-9A-Fa-f]{40}/HASH/g' >&2
    return 1
  fi
  echo "Using signing identity: $EXPECTED_IDENTITY"
}

keychain_close() {
  local keychain=""
  if [[ -f "$STATE/keychain.path" ]]; then
    keychain="$(cat "$STATE/keychain.path")"
  fi
  if [[ -f "$STATE/previous-keychains" ]]; then
    local previous=() line
    while IFS= read -r line; do
      previous+=("$line")
    done <"$STATE/previous-keychains"
    if [[ ${#previous[@]} -gt 0 ]]; then
      security list-keychains -d user -s "${previous[@]}" || true
    fi
  fi
  if [[ -n "$keychain" ]]; then
    security delete-keychain "$keychain" || true
  fi
  rm -rf "$STATE"
}

sign_macho() {
  local app="$1"
  /usr/bin/python3 - "$app" "$EXPECTED_IDENTITY" "$ENTITLEMENTS" <<'PY'
import subprocess
import sys
from pathlib import Path

app = Path(sys.argv[1])
identity = sys.argv[2]
entitlements = sys.argv[3]

def run(argv):
    subprocess.run(argv, check=True)

macho = []
for path in app.rglob("*"):
    if path.is_symlink() or not path.is_file():
        continue
    info = subprocess.run(["file", "-b", str(path)], check=False, capture_output=True, text=True)
    if "Mach-O" in info.stdout:
        macho.append(path)
macho.sort(key=lambda path: len(str(path)), reverse=True)
for path in macho:
    argv = ["codesign", "--force", "--options", "runtime", "--timestamp", "--sign", identity]
    if path == app / "Contents" / "MacOS" / app.stem:
        argv.extend(["--entitlements", entitlements])
    argv.append(str(path))
    run(argv)
for framework in sorted(app.rglob("*.framework"), key=lambda path: len(str(path)), reverse=True):
    if framework.is_symlink():
        continue
    run(["codesign", "--force", "--options", "runtime", "--timestamp", "--sign", identity, str(framework)])
run([
    "codesign", "--force", "--options", "runtime", "--timestamp",
    "--entitlements", entitlements, "--sign", identity, str(app),
])
run(["codesign", "--verify", "--strict", "--verbose=2", str(app)])
PY
}

sign_app() {
  sign_macho "$1"
  local icon
  icon="$(plutil -extract CFBundleIconFile raw "$1/Contents/Info.plist" | tr -d '[:space:]')"
  if [[ -z "$icon" ]]; then
    echo "CFBundleIconFile is missing from $1" >&2
    return 1
  fi
  if [[ ! -f "$1/Contents/Resources/$icon" && ! -f "$1/Contents/Resources/${icon}.icns" ]]; then
    echo "Bundle icon $icon is missing from $1" >&2
    return 1
  fi
}

adhoc_app() {
  codesign --force --deep --sign - "$1"
  codesign --verify --verbose=2 "$1"
}

notarize_app() {
  local app="$1" zip="$2"
  mkdir -p "$(dirname "$zip")"
  ditto -c -k --keepParent "$app" "$zip"
  local log="$STATE/notary.txt"
  set +e
  xcrun notarytool submit "$zip" \
    --key "$STATE/AuthKey.p8" \
    --key-id "$APPLE_API_KEY_ID" \
    --issuer "$APPLE_API_ISSUER_ID" \
    --wait --timeout 20m >"$log" 2>&1
  local status=$?
  set -e
  cat "$log"
  if [[ "$status" -ne 0 ]]; then
    local submission
    submission="$(sed -n 's/^[[:space:]]*id:[[:space:]]*//p' "$log" | head -n 1)"
    if [[ -n "$submission" ]]; then
      xcrun notarytool log "$submission" \
        --key "$STATE/AuthKey.p8" \
        --key-id "$APPLE_API_KEY_ID" \
        --issuer "$APPLE_API_ISSUER_ID" || true
    fi
    return "$status"
  fi
  xcrun stapler staple "$app"
  xcrun stapler validate "$app"
  local assessment="$STATE/spctl.txt"
  set +e
  spctl -a -vv --type exec "$app" >"$assessment" 2>&1
  status=$?
  set -e
  cat "$assessment"
  if [[ "$status" -ne 0 ]]; then
    return "$status"
  fi
  grep -q "accepted" "$assessment"
  grep -q "Notarized Developer ID" "$assessment"
  ditto -c -k --keepParent "$app" "$zip"
}

zip_app() {
  mkdir -p "$(dirname "$2")"
  ditto -c -k --keepParent "$1" "$2"
}

command="${1:-}"
shift || true
case "$command" in
  decide) decide ;;
  keychain-open) keychain_open ;;
  keychain-close) keychain_close ;;
  sign) sign_app "$1" ;;
  adhoc) adhoc_app "$1" ;;
  notarize) notarize_app "$1" "$2" ;;
  zip) zip_app "$1" "$2" ;;
  *)
    echo "Usage: $0 decide|keychain-open|keychain-close|sign|adhoc|notarize|zip" >&2
    exit 2
    ;;
esac
