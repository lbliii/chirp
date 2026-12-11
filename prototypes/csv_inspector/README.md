# Chirp CSV Inspector

A local, single-document macOS prototype. Open a UTF-8 CSV or the built-in
sample, filter to flagged rows, edit a row, and export a corrected copy. Edits
stay in memory until export. The app checks field counts and blank cells. It
accepts files up to 2 MiB and 5,000 data rows.

The window, the private loopback server, and the `.app` build come from
[Chirp Desktop](../chirp_desktop/README.md). This directory owns the document
routes and the native save dialog, which is why `pyproject.toml` sets
`entry = "main:main"` instead of a plain `app` object.

## Run the routes

From the Chirp checkout, with the dev environment installed:

```sh
uv run pytest prototypes/csv_inspector -q
```

That covers import, edit, export, and the atomic file replace. It does not
open a window.

## Build the macOS app

On a Mac, from this directory:

```sh
./script/build_and_run.sh
./script/build_and_run.sh --build
```

The script creates a CPython 3.14t virtualenv, installs the checkout with the
forms and sessions extras plus `bengal-chirp-desktop[build]`, and runs
`chirp-desktop build`. The forms extra parses uploads. The sessions extra is
imported while Chirp checks middleware order at freeze, even though this app
does not enable sessions.

From any machine, the plan (no `.app`) is:

```sh
chirp-desktop build --project prototypes/csv_inspector --dry-run
```

Smoke-test a built app from this directory:

```sh
open -n -W --stdout /tmp/chirp-csv-smoke.json --stderr /tmp/chirp-csv-smoke.log \
  'dist/Chirp CSV Inspector.app' --args --smoke-test
cat /tmp/chirp-csv-smoke.json
```

The icon is `icon.png`. Signing, notarization, and the `desktop-v*` tag are
in the [Chirp Desktop release notes](../chirp_desktop/RELEASING.md). The macOS
workflow rebuilds this app on Apple Silicon. The exact local commands are in
the Chirp Desktop README.

## Where the pieces live

| Piece | Where |
| --- | --- |
| Import, validate, edit, export | `inspector.py`, `templates/index.html`, Chirp's offline htmx bundle |
| Save dialog and atomic replace | `desktop.py` |
| Window lifetime and launch cookie | `chirp_desktop.session.serve_window`, called from `main.py` |
| Bundle plan | `[tool.chirp-desktop]` in `pyproject.toml` |

Windows WebView2 and PyShip are not part of this command. `main.py` still
selects the Edge Chromium GUI on `win32` for a source run. Packaging that
run is an open question recorded in the Chirp Desktop README.
