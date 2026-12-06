#!/usr/bin/env bash
# Build Chirp CSV Inspector.app with CPython 3.14t and, by default, open it.
# macOS only. On Linux, `chirp-desktop build --dry-run` prints the same plan.
set -euo pipefail

cd "$(dirname "$0")/.."
mode="${1:-run}"
case "$mode" in
    run|--build) ;;
    *) echo "Usage: $0 [--build]" >&2; exit 2 ;;
esac

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Build the macOS .app on a Mac. From the repo: chirp-desktop build --project prototypes/csv_inspector --dry-run" >&2
    exit 1
fi

repo="$(cd ../.. && pwd)"
if [[ ! -x .venv-ft/bin/python ]]; then
    uv venv --python 3.14t .venv-ft
fi
uv pip install --python .venv-ft/bin/python \
    -e "${repo}[forms,sessions]" \
    -e "${repo}/prototypes/chirp_desktop[build]"
.venv-ft/bin/chirp-desktop build --project .
if [[ "$mode" == "run" ]]; then
    open "dist/Chirp CSV Inspector.app"
fi
