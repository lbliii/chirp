# Chirp Desktop

Prototype companion for opening an existing Chirp app in a macOS window and
packaging that window as a double-clickable `.app`. It is not part of the
`bengal-chirp` wheel and it does not change `src/chirp`.

The package name is `bengal-chirp-desktop`. The command is `chirp-desktop`.
The Ollama example's window is named **Chirp Ollama Chat**. A separate coding
workspace called Perch is not this package; see the open questions below.

PyShip is not used. macOS packaging is a PyInstaller `--windowed` bundle.
Windows installers stay deferred.

## What a project configures

Exactly one of `app` or `entry`:

```toml
[tool.chirp-desktop]
app = "app:app"            # a Chirp application object
name = "My App"
bundle-id = "com.example.myapp"
resources = ["templates"]  # copied into the bundle next to the app module
```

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

When the app sets `htmx=True` at the bundled pin (4.0.2), `run` serves the
verified bundle from `/_desktop/assets/`. Chirp injects those same-origin
scripts into full HTML responses. Launching the app without desktop asset
preparation uses the usual CDN defaults. Existing layouts can keep calling
`desktop_htmx()` and Chirp will use the scripts already present in the page.

## Attach to a running local service

An `entry` application that manages its own service can open its ready-to-use
launch URL on the main thread:

```python
from chirp_desktop.host import open_window

open_window(launch_url, title="My App")
```

`open_window` accepts an HTTP or HTTPS loopback URL. The application owns
service startup, authentication, and shutdown. Closing the window returns
control to the entry point. Use `on_ready` to drive a loaded window in a smoke
test and `window_context` for application-specific setup and cleanup around
the GUI session. If the service uses Chirp with managed htmx, call
`chirp_desktop.assets.prepare_assets(app)` before the application freezes.
The current desktop bundle requires `package:vendor/htmx-4.0.2` in its resources
when enabling managed htmx in a packaged app.

## One service for many clients

`connect` starts a loopback service for an app id, or attaches when that
service is already healthy. The descriptor is `service.json` inside
`<data-dir>/<app-id>/`. That directory is mode `0700` and the file is mode
`0600`. A descriptor whose process is dead, or that fails the health proof, is
replaced. The new service does not send its credential to the old port.

```python
from chirp_desktop.host import open_window
from chirp_desktop.service import (
    InstancePolicy,
    LifetimePolicy,
    ServicePolicy,
    connect,
    redeem_ticket,
)

service = connect(
    "myapp",
    data_dir,
    app=app,
    policy=ServicePolicy(
        instance=InstancePolicy.MULTI_WINDOW,
        lifetime=LifetimePolicy.UNTIL_STOP,
    ),
)
if service.should_open_window:
    ticket = service.issue_ticket("window", "Main")
    open_window(service.launch_url(ticket), title="Main")

cli = redeem_ticket(service.url, service.issue_ticket("cli", "watch"))
```

Each window gets its own HttpOnly `SameSite=Strict` cookie. A CLI or agent
client gets its own bearer token from `redeem_ticket`. Revoking one client
leaves the others signed in. An authenticated request sets
`scope["chirp.client"]` to that client's id, kind, and label. Requests with a
foreign `Host`, a foreign `Origin`, or `Sec-Fetch-Site: cross-site` are
rejected.

The default policy is `single_window` and `quit_with_last_window`. A second
`connect` on a single-window service returns `should_open_window` false; this
package does not focus the existing window. Releasing the last window stops a
`quit_with_last_window` service. `until_stop` keeps it until `close()`.

`chirp-desktop run` still opens one window and stops its server when that
window closes. Call `connect` from an entry point when several windows and a
CLI share one process.

Still separate: focusing the existing window, a frozen `--service` re-exec,
idle shutdown, and Unix-socket peer credentials.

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
- Attach-or-start: two windows and a CLI share one service, revoking one
  client leaves the others working, a stale descriptor is replaced, and a bad
  Host, Origin, or Sec-Fetch-Site is rejected. The descriptor file is mode
  `0600`.
- Managed htmx stays on the CDN until `prepare_assets` rewrites the pin, and
  the rewritten bytes match the manifest hashes.
- `chirp-desktop build --dry-run` for the Ollama example and the CSV inspector:
  name, bundle id, entry script, hidden imports, and resource destinations.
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
- **Packaging.** PyInstaller is the build that already produced one Mac app.
  Signing, notarization, and updates are still the app author's step. PyShip
  remains a Windows-installer question, not the Mac path.
