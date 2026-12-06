# Chirp Desktop

Prototype companion for opening an existing Chirp app in a macOS window and
packaging that window as a double-clickable `.app`. It is not part of the
`bengal-chirp` wheel and it does not change `src/chirp`.

The package name is `bengal-chirp-desktop`. The command is `chirp-desktop`.
The Ollama example's window is named **Chirp Ollama Chat**. A separate coding
workspace called Perch is not this package; see the open questions below.

PyShip is not used. macOS packaging is a PyInstaller `--windowed` bundle.
Windows installers stay deferred. Signing, notarization, and the
`desktop-v*` tag are in [RELEASING.md](RELEASING.md).

## What a project configures

Exactly one of `app` or `entry`:

```toml
[tool.chirp-desktop]
app = "app:app"            # a Chirp application object
name = "My App"
bundle-id = "com.example.myapp"
resources = ["templates"]  # copied into the bundle next to the app module
icon = "icon.png"          # 1024x1024 PNG, or an .icns; optional
```

`icon` is a project-relative 1024x1024 PNG or an `.icns` file. On macOS,
`build` turns a PNG into an `.icns` with `sips` and `iconutil`, passes that
file to PyInstaller `--icon`, and sets `CFBundleIconFile`. `--icon` on the
command line overrides the config. Without an icon the bundle uses the
generic macOS icon. `build --dry-run` prints the planned icon on any host.

`entry = "main:main"` is the other shape. Use it when the app has to see the
native window, which is how CSV Inspector presents the macOS save dialog.
`run` calls that function. `build` packages it. Do not pass `--smoke` for an
`entry` project; the entry owns `--smoke-test` itself.

A resource is a project-relative file or directory. `package:` reads from this
package instead, which is how the inspector bundles the pinned htmx files:

```toml
resources = ["templates", "static", "sample.csv", "package:vendor/htmx-4.0.2"]
```

## Commands

From a checkout, with this directory on `PYTHONPATH` (the repo's pytest config
does that; a Mac build venv should install the package):

```sh
chirp-desktop run --project examples/standalone/ollama
chirp-desktop build --project examples/standalone/ollama --dry-run
chirp-desktop build --project prototypes/csv_inspector --dry-run
```

`run` starts Pounce on `127.0.0.1` and an OS-assigned port, on one async
worker, and opens the page in a pywebview window. The launch URL is a one-time
ticket. It sets an HttpOnly `SameSite=Strict` cookie and redirects to `/`.
Other hosts, a second use of the ticket, and cross-origin writes get 403.

`build --dry-run` prints the PyInstaller arguments and the generated entry
script. It does not write a bundle and it does not require macOS. `build`
without `--dry-run` writes `dist/<name>.app` and only runs on Darwin.

When the app sets `htmx=True` at the bundled pin (4.0.2), `run` registers a
`desktop_htmx()` template global and serves those scripts from
`/_desktop/assets/`. The Ollama template calls it only when that global
exists, so `python app.py` still uses the CDN. Chirp's injector sees
`data-chirp="htmx"` and does not add a second copy. This reaches into
`chirp.app.htmx_manifest` and `chirp.server.htmx` because there is no public
"serve the managed pin locally" setting. That seam is an open question.

## macOS: build and open Chirp Ollama Chat

These commands are for a Mac with uv and the free-threaded 3.14 build. They
were not run in CI. CI runs the dry-run and the tests below on Linux.

```sh
git clone https://github.com/lbliii/chirp.git
cd chirp
git checkout <this-branch>

uv venv --python 3.14t .venv-desktop
uv pip install --python .venv-desktop/bin/python \
  -e '.[ai,markdown,sessions]' \
  -e 'prototypes/chirp_desktop[build]'

# That -e install is PEP 660. PyInstaller does not follow it on its own.
# chirp-desktop build passes the chirp_desktop source with --paths, adds
# --collect-submodules chirp_desktop, and names chirp_desktop.host and
# chirp_desktop.session as hidden imports. A non-editable install also works.

# Plan only. Safe anywhere, including this Mac before the long build.
.venv-desktop/bin/chirp-desktop build \
  --project examples/standalone/ollama \
  --dry-run

# Produces examples/standalone/ollama/dist/Chirp Ollama Chat.app
.venv-desktop/bin/chirp-desktop build \
  --project examples/standalone/ollama

open "examples/standalone/ollama/dist/Chirp Ollama Chat.app"
```

Ollama itself is not inside the bundle. Install it, run `ollama serve`, and
`ollama pull llama3.2:3b` (or whichever tag you want). If the server is down
or has no models, the window says which command to run and disables Send.

To embed the window smoke check, pass `--smoke` at build time and launch the
binary inside the bundle so the environment variable is visible. `open` does
not forward variables reliably.

```sh
.venv-desktop/bin/chirp-desktop build \
  --project examples/standalone/ollama \
  --smoke prototypes/chirp_desktop/checks/ollama_window.py

# Ollama stopped:
CHIRP_DESKTOP_CHECK=unavailable \
  "examples/standalone/ollama/dist/Chirp Ollama Chat.app/Contents/MacOS/Chirp Ollama Chat" \
  --smoke-test

# Ollama running, no models:
CHIRP_DESKTOP_CHECK=empty \
  "examples/standalone/ollama/dist/Chirp Ollama Chat.app/Contents/MacOS/Chirp Ollama Chat" \
  --smoke-test

# Ollama running with a model. Optional: CHIRP_DESKTOP_CHECK_MODEL=llama3.2:3b
"examples/standalone/ollama/dist/Chirp Ollama Chat.app/Contents/MacOS/Chirp Ollama Chat" \
  --smoke-test
```

The live case asks the model to multiply 41 by 19 through the `calculate`
tool and waits until the page shows 779. That depends on the model actually
calling the tool.

A source run, without packaging, is:

```sh
.venv-desktop/bin/chirp-desktop run --project examples/standalone/ollama
```

## macOS: CSV Inspector

The inspector was already built as a `.app` on Apple Silicon, CPython 3.14t,
before this package existed. This branch routes that build through the same
command. From `prototypes/csv_inspector` on a Mac:

```sh
./script/build_and_run.sh          # build with 3.14t and open the app
./script/build_and_run.sh --build  # build only
```

Or, from the repo root, using the venv above (the inspector also needs the
forms extra, which the shell script installs):

```sh
uv pip install --python .venv-desktop/bin/python -e '.[forms,sessions]'
.venv-desktop/bin/chirp-desktop build --project prototypes/csv_inspector
open "prototypes/csv_inspector/dist/Chirp CSV Inspector.app"
```

The packaged smoke test lives in the inspector entry, not in `--smoke`:

```sh
open -n -W --stdout /tmp/chirp-csv-smoke.json --stderr /tmp/chirp-csv-smoke.log \
  "prototypes/csv_inspector/dist/Chirp CSV Inspector.app" --args --smoke-test
cat /tmp/chirp-csv-smoke.json
```

That opens a real window, feeds a CSV to the file input, edits a flagged row,
and checks that export becomes available. It records the interpreter, whether
the process is frozen, and whether the GIL is enabled after the edit.

## What Linux CI actually checks

- Private-window rules, as an ASGI app and through a real Pounce port.
- Managed htmx stays on the CDN until `prepare_assets` rewrites the pin, and
  the rewritten bytes match the manifest hashes.
- `chirp-desktop build --dry-run` for the Ollama example and the CSV inspector:
  name, bundle id, entry script, hidden imports, resource destinations,
  `--paths` to the `chirp_desktop` source, `--collect-submodules chirp_desktop`,
  and `CFBundleIconFile`.
- `build` on a non-Mac host exits with an error instead of writing a fake `.app`.
- The Ollama page explains a down server, an empty library, and a bad model list.
- CSV import, edit, and export over HTTP, and the atomic file replace used by
  the save dialog. The dialog itself needs pywebview.

## What is not verified here

- No `.app` was produced. PyInstaller, pywebview, WKWebView, code signing, and
  Gatekeeper were not run.
- The Ollama smoke check was not driven against a live model.
- Notarization, Developer ID signing, and a clean-machine install were not run.
- Windows (WebView2, a native save dialog, a GIL reading, PyShip) was not run.
- `package:vendor/htmx-4.0.2` is planned as a PyInstaller `--add-data` pair
  with the same shape as the inspector build that previously ran on a Mac.
  The on-disk layout inside a new bundle was not opened.

## Open questions

- **Name.** The installable is `bengal-chirp-desktop` and the command is
  `chirp-desktop`, matching the rest of the Bengal package names. The product
  words "Chirp Desktop" and the demo name "Perch" are not settled. This branch
  does not ship Perch. It ships the existing Ollama chat as "Chirp Ollama Chat".
- **Packaging.** PyInstaller is the Mac build. Signing, notarization, the
  Apple secrets, and the `desktop-v*` tag are in
  [RELEASING.md](RELEASING.md). PyShip remains a Windows-installer question.
- **Public htmx seam.** Offline managed assets import Chirp modules that are
  not in `from chirp import ...`. A supported `AppConfig` switch would retire
  that import. It is not added here, because it would be a public contract.
- **Native window.** Generic apps use `app`. Apps that need the window object
  use `entry`. A callback on the generic host could replace `entry` later if
  a second native dialog shows up. One inspector is not enough to add it.
