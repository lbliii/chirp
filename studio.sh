#!/bin/sh
# Run the same immutable Docs runner as the Pages job, outside the project environment.
set -eu
cd "$(dirname "$0")"
rev=$(sed -n 's|.*lbliii/furatena/\.github/actions/docs-theme-stress@\([a-f0-9]\{40\}\)$|\1|p' .github/workflows/pages.yml)
[ "${#rev}" = 40 ] || { echo "Missing Docs action revision in pages.yml" >&2; exit 1; }
unset PYTHON_GIL
exec uv run --no-project --python 3.14 \
  "https://raw.githubusercontent.com/lbliii/furatena/$rev/.github/actions/docs-theme-stress/run.py" \
  chirp --studio "$@"
