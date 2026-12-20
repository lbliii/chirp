# Perch

Supported way to open an existing Chirp app in a macOS window and package that
window as a double-clickable `.app`. The distribution is `chirp-perch`
in this directory. It is versioned with Chirp and is not inside the
`bengal-chirp` wheel. `python app.py` is unchanged.

The command is `perch`. `chirp desktop` runs the same subcommands.
`chirp-desktop` still runs them and prints a deprecation warning; it will be
removed in the next minor release. The import is `chirp_desktop`. Those names
are one record, `chirp.packaging.IDENTITY`.
The Ollama example's window is named Chirp Ollama Chat.

Requirements: free-threaded Python 3.14 and macOS to build or open a `.app`.
`build --dry-run` runs on any host. Unsupported: Windows bundles, Linux
bundles, and auto-update. PyShip is not used. macOS packaging is a PyInstaller
`--windowed` bundle. Signing, notarization, and the `perch-v*` tag are in
[RELEASING.md](RELEASING.md). `perch build` does not sign the bundle.

## Experimental Swift host

To opt into the native host, use Swift 6.2 and add this directory from a pinned
`perch-v*` checkout as a local Swift package. Link the `ChirpDesktopHost` library
into your macOS 13 or later app. Its `DesktopWindowController` opens an
HTTP(S) URL on `127.0.0.1` or `::1` in WKWebView. Your executable owns service
startup, authentication, and app bundle assembly. The Python CLI continues to
open PyWebView windows and build PyInstaller bundles.

On macOS, run the origin tests from a Chirp checkout:

```sh
swift test --package-path desktop
```

## What a project configures

Exactly one of `app` or `entry`:

```toml
[tool.perch]
app = "app:app"            # a Chirp application object
name = "My App"
bundle-id = "com.example.myapp"
resources = ["templates"]  # copied into the bundle next to the app module
icon = "icon.png"          # 1024x1024 PNG, or an .icns; optional
```

`[tool.chirp-desktop]` and `[tool.chirp.desktop]` are still accepted and print
a deprecation warning. Set only one table. They will be removed in the next
minor release.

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
package instead. Pinned htmx and Alpine files ship inside `bengal-chirp`.
The Chirp PyInstaller hook collects that package data. The inspector does not list a separate
htmx resource:

```toml
resources = ["templates", "static", "sample.csv"]
```

[Move a PyInstaller data flag to Perch](https://lbliii.github.io/chirp/docs/quality/deployment/desktop/#move-a-pyinstaller-data-flag-to-perch).
If [a CSV goes missing in the bundle](https://lbliii.github.io/chirp/docs/quality/deployment/desktop/#why-pyinstaller-cannot-find-a-data-file), compare the build plan with the path the app opens.
[Diagnose a blank or incomplete page](https://lbliii.github.io/lbliii/python-web-troubleshooting/).

[Check a PyInstaller data mapping](https://lbliii.github.io/lbliii/pyinstaller-data-checker/) · [Download the Python example](https://lbliii.github.io/lbliii/assets/labs/perch.zip)

## Commands

From a checkout, with this directory on `PYTHONPATH` (the repo's pytest config
does that; a Mac build venv should install the package):

```sh
perch run --project examples/standalone/ollama
perch build --project examples/standalone/ollama --dry-run
perch build --project prototypes/csv_inspector --dry-run
```

`chirp desktop` accepts the same arguments. `chirp-desktop` still runs and
prints a deprecation warning.

`run` starts Pounce on `127.0.0.1` and an OS-assigned port, on one async
worker, and opens the page in a pywebview window. The launch URL is a one-time
ticket. It sets an HttpOnly `SameSite=Strict` cookie and redirects to `/`.
Other hosts, a second use of the ticket, and cross-origin writes get 403.

## Window lifecycle

`perch run` and a built `app` bundle use one shutdown path for the close
button, Cmd-Q, SIGTERM, and SIGINT.

1. Pounce becomes ready. `@app.on_startup` runs then, before the window is shown.
2. The window is created and shown.
3. A close button or Cmd-Q runs `@desktop.on_close_requested` hooks on the GUI
   thread. Return `False` to keep the window open. SIGTERM and SIGINT skip the
   veto and continue at the next step.
4. The host emits `pounce.worker.draining` with reason `window-closed`. Open
   SSE streams receive `http.disconnect` and end. New connections are refused.
5. `@app.on_shutdown` runs. `chirp_desktop.lifecycle.closing_reason()` is
   `window-closed`, `sigterm`, or `sigint`.
6. The server thread joins and the port is closed. Streams have 5 seconds to
   finish. The host then waits 2 more seconds for the thread. If it is still
   alive, the host logs the reason and raises
   `RuntimeError: Pounce did not stop after closing the window.`

```python
from chirp_desktop.lifecycle import CloseRequest, Desktop, closing_reason

desktop = Desktop()

@desktop.on_close_requested
def keep_unsaved(request: CloseRequest) -> bool:
    return not editor.dirty

@app.on_shutdown
def stopped() -> None:
    reason = closing_reason()
```

Pass `desktop=desktop` to `chirp_desktop.host.run_app`. `on_close_requested=`
registers one hook without a `Desktop` object. Hooks are synchronous.

`[tool.perch]` `single-instance` defaults to true. The owner holds an advisory
lock and a mode `0600` socket under `~/Library/Application Support/<bundle-id>/`
on macOS, or `$XDG_DATA_HOME/<bundle-id>/` elsewhere. A second launch asks that
socket to focus the window and exits. A lock left by a killed process is
replaced on the next launch. After a normal exit the socket and the lock file
are gone. Set `single-instance = false` for an app that wants more than one
window. `run_app(..., single_instance=False)` is the same switch.

`connect` is separate. A second `connect` on a `single_window` service still
returns `should_open_window` false and does not focus the window.

`build --dry-run` prints the PyInstaller arguments and the generated entry
script. It does not write a bundle and it does not require macOS. The plan
comes from the app's routes, template directories, and static directory, plus
each layer's PyInstaller hook. Chirp ships `src/chirp/__pyinstaller`. Pounce
ships its own hook when that package includes one. Kida does not ship a hook
yet, so the plan marks a fallback that copies Kida's metadata and package data
without naming Kida's modules. `build` without `--dry-run` writes
`dist/<name>.app` and only runs on Darwin.

`run` sets `managed_assets="bundle"` unless the app already set
`htmx_asset_prefix`. Chirp then injects the pinned htmx and Alpine scripts
from `/_chirp/assets/`. `python app.py` leaves the setting at `"cdn"`.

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
the GUI session. If the service uses Chirp and should stay offline, call
`chirp_desktop.offline.enable_bundled_assets(app)` before the application
freezes. That sets `managed_assets="bundle"`. The packaged build already
collects the files through the Chirp PyInstaller hook.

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
`connect` on a single-window service returns `should_open_window` false and
does not focus the existing window. `perch run` focuses that window; see
Window lifecycle above. Releasing the last window stops a
`quit_with_last_window` service. `until_stop` keeps it until `close()`.

`perch run` still opens one window and stops its server when that
window closes. Call `connect` from an entry point when several windows and a
CLI share one process.

Still separate from `connect`: focusing its window, a frozen `--service`
re-exec, idle shutdown, and Unix-socket peer credentials. `perch run` does
focus the existing `run_app` window.

## macOS: build and open Chirp Ollama Chat

These commands are for a Mac with uv and the free-threaded 3.14 build.
Linux CI runs the dry-run and the desktop tests. The frozen fixture smoke
runs on the macOS arm64 workflow, not in that Linux job. The Ollama and
CSV Inspector bundles are not built by that smoke.

```sh
git clone https://github.com/lbliii/chirp.git
cd chirp
git checkout <this-branch>

uv venv --python 3.14t .venv-desktop
uv pip install --python .venv-desktop/bin/python \
  -e '.[ai,markdown,sessions]' \
  -e 'desktop[build]'

# That -e install is PEP 660. PyInstaller does not follow it on its own.
# perch build passes the chirp_desktop source with --paths and
# collects that package. Chirp, Kida, and Pounce come from each layer's hook,
# or from a marked package-level fallback when the hook is missing.
# A non-editable install also works.

# Plan only. Safe anywhere, including this Mac before the long build.
.venv-desktop/bin/perch build \
  --project examples/standalone/ollama \
  --dry-run

# Produces examples/standalone/ollama/dist/Chirp Ollama Chat.app
.venv-desktop/bin/perch build \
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
.venv-desktop/bin/perch build \
  --project examples/standalone/ollama \
  --smoke desktop/checks/ollama_window.py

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
.venv-desktop/bin/perch run --project examples/standalone/ollama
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
.venv-desktop/bin/perch build --project prototypes/csv_inspector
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

## Windowless frozen smoke

`perch smoke` builds `prototypes/desktop_fixture` and proves the
frozen executable can serve a page without opening a window. The fixture
renders a Kida template, posts a form, and sends one SSE event. It does
not call Ollama. The workflow is
`.github/workflows/desktop-frozen-smoke.yml`. Signing and notarization
are a different workflow (`desktop-macos.yml` in the signed-release pull
request). This command does not call them.

The frozen executable is launched with `--service`, which runs
`serve_headless` instead of pywebview. The smoke redeems the one-time
launch ticket, fetches `/`, reads `/events`, and posts the form. It then
checks that the process is frozen, that a free-threaded build has the GIL
disabled, that every TCP socket is loopback, and that the process and
port are gone after shutdown.

From a Mac with the free-threaded 3.14 build:

```sh
uv venv --python 3.14t .venv-desktop
uv pip install --python .venv-desktop/bin/python \
  -e '.[sessions]' \
  -e 'desktop[build]'

.venv-desktop/bin/perch smoke \
  --project prototypes/desktop_fixture \
  --output desktop-smoke.json
```

The command writes `desktop-smoke.json` (`chirp.desktop-smoke/1`) with the
uncompressed `.app` size, a zip size, cold and warm launch times, idle and
post-render RSS, and three phase timestamps. Those numbers are recorded
and are not compared to a budget. The GUI `--smoke-test` path stays
manual. This command does not open a window.

`import_s` and `listen_s` are seconds from the executable's first Python
line until imports finish and until the port accepts connections.
`first_byte_s`, `cold_launch_s`, and `warm_launch_s` are seconds from
process spawn, measured by the smoke, and stop when the page body arrives.
`app_bytes` sums regular files in the bundle. On macOS, `zip_bytes` is a
`ditto` zip of the `.app`.

The same service checks, without PyInstaller, are what
`desktop/tests/test_smoke.py` runs on any platform.
`perch smoke` itself requires a macOS arm64 free-threaded build,
because that is the host that produces the `.app`.

## What Linux CI actually checks

- Private-window rules, as an ASGI app and through a real Pounce port.
- Attach-or-start: two windows and a CLI share one service, revoking one
  client leaves the others working, a stale descriptor is replaced, and a bad
  Host, Origin, or Sec-Fetch-Site is rejected. The descriptor file is mode
  `0600`.
- A desktop launch sets `managed_assets="bundle"` unless `htmx_asset_prefix`
  is already set, and the served bytes match the manifest hashes.
- `macos_release.sh decide` prints `adhoc` when all five Apple secrets are
  absent, `signed` when all five are set, and refuses a partial set.
- `perch build --dry-run` for the Ollama example and the CSV inspector:
  name, bundle id, entry script, hidden imports, resource destinations,
  `--paths` to the `chirp_desktop` source, `--collect-submodules chirp_desktop`,
  and `CFBundleIconFile`.
- `build` on a non-Mac host exits with an error instead of writing a fake `.app`.
- The windowless service protocol for the fixture: rendered page, form post,
  one SSE event, loopback sockets, and a clean shutdown. That run is not frozen.
- The Ollama page explains a down server, an empty library, and a bad model list.
- CSV import, edit, and export over HTTP, and the atomic file replace used by
  the save dialog. The dialog itself needs pywebview.

## What is not verified here

- Linux CI does not produce a `.app`. PyInstaller, pywebview, and WKWebView
  run on macOS: the `desktop-macos` workflow builds, signs, and notarizes, and the
  frozen-smoke workflow builds the fixture and runs the windowless smoke. The
  smoke does not open a window, and it does not sign or notarize.
- App size and startup time are recorded on the smoke workflow and are not
  enforced. A budget file is not committed yet.
- The Ollama smoke check was not driven against a live model in this checkout.
- Developer ID notarization and `spctl` run in the `desktop-macos` workflow when all
  five Apple secrets are set. With the secrets absent, the job ad-hoc signs and
  skips notarization. A clean-machine install was not run here.
- Windows (WebView2, a native save dialog, a GIL reading, PyShip) was not run.
- The fixture smoke fetches the bundled htmx script from the frozen app.
  The Ollama and CSV Inspector bundles are not opened by that job.

## Open questions

- **Name.** The supported names are `chirp-perch`, `perch`, and `chirp desktop`.
  `chirp-desktop` is a deprecated command alias for one minor release.
  They live in `chirp.packaging.IDENTITY`. This package
  ships the existing Ollama chat as Chirp Ollama Chat.
- **Packaging.** PyInstaller is the Mac build. Signing, notarization, the
  Apple secrets, and the `perch-v*` tag are in
  [RELEASING.md](RELEASING.md). When those secrets are absent, the workflow
  ad-hoc signs and skips notarization. PyShip remains a Windows-installer
  question.
- **Native window.** Generic apps use `app`. Apps that need the window object
  use `entry`, including `open_window` for an existing loopback service. A
  callback on the generic host could replace `entry` later if a second native
  dialog shows up. One inspector is not enough to add it.
