---
title: "Package a Python web app for macOS with Chirp and Perch"
nav_title: "Perch"
description: "Turn a Chirp web app into a macOS app with Perch. Diagnose a blank PyInstaller window and missing data when launched from Finder."
draft: false
weight: 50
lang: en
type: doc
tags: [deployment, desktop, macos, packaging]
keywords: [perch, chirp-perch, chirp-desktop, pywebview, pyinstaller, wkwebview]
category: guide
---

Building an existing project? Start from a Chirp checkout on macOS with
free-threaded Python 3.14. Install the local `desktop[build]` package as
shown below. Run `perch build --dry-run` to inspect the plan before
building. Check the app name, entry point and resources. A dry run
creates no bundle. Signing and notarization are separate release steps.

Perch is a supported way to open a Chirp app in a macOS window and to
package that window as a `.app`. To generate a project that is ready for
that window, see
[[docs/quality/deployment/build-desktop-app|Build a desktop app with Chirp]].
The distribution is `chirp-perch`,
the Python import is `chirp_desktop`, and the command is `perch`.
`chirp desktop` runs the same subcommands. `chirp-desktop` still runs them
and prints a deprecation warning; it will be removed in the next minor
release. The package lives in `desktop/` in the Chirp repository and
uses the same version number as `bengal-chirp`. It is not inside the
`bengal-chirp` wheel. `python app.py` is unchanged and still loads htmx from
the CDN unless the app sets `managed_assets` itself.

## Requirements

- macOS to build or open a `.app`
- Free-threaded Python 3.14 (`3.14t`) for the supported build
- `pywebview` 6.2.1, installed with the desktop distribution
- PyInstaller 6.22.3, the `build` extra, only when you produce a bundle

`perch build --dry-run` prints the plan on any host, including Linux.
It does not write a bundle.

## Unsupported

- Windows app bundles, including WebView2 packaging
- Linux app bundles
- Auto-update
- Mac App Store submission

Signing and notarization are a separate macOS release script in
`desktop/RELEASING.md`. `perch build` does not sign the bundle.

## Install

From a Chirp checkout, with the free-threaded interpreter:

```bash
uv venv --python 3.14t .venv-desktop
uv pip install --python .venv-desktop/bin/python \
  -e '.[sessions]' \
  -e 'desktop[build]'
```

## Configure

Exactly one of `app` or `entry`:

```toml
[tool.perch]
app = "app:app"
name = "My App"
bundle-id = "com.example.myapp"
resources = ["templates"]
```

`app` opens that Chirp application in the desktop window. `entry` is the
escape hatch for an application that must see the native window, such as the
CSV inspector's save dialog:

```toml
[tool.perch]
entry = "main:main"
name = "My App"
bundle-id = "com.example.myapp"
```

`[tool.chirp-desktop]` and `[tool.chirp.desktop]` are still accepted and print
a deprecation warning. Set only one table. They will be removed in the next
minor release.
A desktop launch sets `managed_assets="bundle"` unless the app already set
`htmx_asset_prefix`.

## Commands

The Ollama demo imports `httpx` and uses Patitas for highlighted Markdown.
Install its dependencies in the same environment and activate it before
running the examples.

```bash
uv pip install --python .venv-desktop/bin/python httpx 'patitas[syntax]'
source .venv-desktop/bin/activate
```

```bash
perch run --project examples/standalone/ollama
perch build --project examples/standalone/ollama --dry-run
perch build --project prototypes/csv_inspector --dry-run
```

`chirp desktop` is the same command surface. `chirp-desktop` still runs and
prints a deprecation warning. `run` listens on `127.0.0.1` and
an OS-assigned port, then opens one window. `@app.on_startup` runs when that
listener is ready, before the window is shown. Closing the window, Cmd-Q,
SIGTERM, and SIGINT all drain open SSE streams (`pounce.worker.draining`,
reason `window-closed`) and then run `@app.on_shutdown`. Streams have 5
seconds to finish. `closing_reason()` reports which trigger was accepted.
`Desktop.on_close_requested` can veto the close button and Cmd-Q by returning
false. Signals are not vetoed.

`single-instance` defaults to true. A second launch focuses the open window
and exits. The lock is an owner-only socket under
`~/Library/Application Support/<bundle-id>/`. Set `single-instance = false`
to allow another window. `build --dry-run` prints the
PyInstaller arguments. The plan reads the app's routes, template directories,
and static directory. Chirp's hook collects the framework. Pounce's hook
collects the server when that package ships one. Kida does not ship a hook
yet, so the plan marks a fallback that copies Kida's metadata and package
data without naming Kida's modules. A real `.app` is written only on macOS.

The Ollama chat and CSV inspector examples are the two demo apps. Their
project tables live next to each app.

## Why PyInstaller cannot find a data file

A report opens in your browser. You package the same app for macOS and
get `FileNotFoundError` for `sample.csv`. Start with the build plan. It
can tell you whether the file was included before you change any Python.

[Check the planned bundle path](https://lbliii.github.io/lbliii/pyinstaller-data-checker/) before a full build. Change `sample.csv:.` to `sample.csv:data` and compare it with the path the module opens. The download repeats the check against Perch’s dry run.

Try this in a fresh folder with the environment above active. Put a file
called `sample.csv` next to `app.py` and create `templates/report.html`.
For this dry run, the files can be empty. Save these two lines as `app.py`.

```python
from chirp import App
app = App()
```

Use this `pyproject.toml` for the first run.

```toml
[tool.perch]
app = "app:app"
name = "Report"
bundle-id = "com.example.report"
```

Run `perch build --dry-run` in that folder. Look for `--add-data` in
the PyInstaller arguments. Perch finds the template directory through
the app. It has no way to infer which CSV file your code will open.

Add `resources = ["sample.csv"]` under `[tool.perch]` and repeat the
command. Compare the ends of the paths in the two plans.

```text
Project                  First plan              With resources
├── app.py               app:app                 app:app
├── templates/           …/templates:templates   …/templates:templates
│   └── report.html
└── sample.csv           absent                  …/sample.csv:.
```

The part after the colon is the [destination inside the bundle](https://pyinstaller.org/en/stable/spec-files.html#adding-data-files).
The dot puts the CSV beside the top-level module. If that mapping is
already present, check how the report opens the file. A relative path
like `open("sample.csv")` starts from the working directory, which can
change when someone opens the app from Finder.

Read the bundled sample [relative to the module](https://pyinstaller.org/en/stable/runtime-information.html#using-file)
in `app.py`.

```python
from pathlib import Path

sample = Path(__file__).with_name("sample.csv")
rows = sample.read_text(encoding="utf-8").splitlines()
```

Build the real app and open it from Finder to test that last step. Keep
the bundled sample read-only. Save edits in the user’s
[application data directory](/chirp/docs/quality/deployment/build-desktop-app/).

## Why is my PyInstaller window blank when the source app works?

Make the Report project above show one value before adding the full
interface. Keep `resources = ["sample.csv"]` in the configuration.
Put `city` on the first line of `sample.csv` and `Oslo` on the second.
Replace `app.py` with this small Chirp application.

```python
from pathlib import Path
from chirp import App

app = App()

@app.route("/")
def report():
    sample = Path(__file__).resolve().with_name("sample.csv")
    if not sample.is_file():
        return "Report loaded. The sample is missing."
    rows = sample.read_text(encoding="utf-8").splitlines()
    return "Report loaded. Oslo found." if "Oslo" in rows else "Check the CSV."
```

From the Report folder on macOS, with the desktop environment active,
run each command in turn. Quit the first window before building.

```bash
perch run
perch build --dry-run
perch build
open "dist/Report.app"
```

```text
Perch window → loopback server → GET / → app.py → sample.csv
                 startup           route            data
```

Expect “Report loaded. Oslo found.” in both windows. If only the
packaged window says the sample is missing, the route ran. Check
[which path the bundle contains](https://lbliii.github.io/lbliii/pyinstaller-resource-paths/)
and compare it with the module-relative lookup.

If even the fallback message is missing, run `dist/Report.app/Contents/MacOS/Report`
from Terminal and inspect startup errors. Temporarily return a fixed
string from the route to isolate file access. When the fixed string
works, restore one resource at a time. When it fails, check the entry
point and the local server before adding more data files.

## Move a PyInstaller data flag to Perch

If your existing macOS build uses
[`--add-data "sample.csv:."`](https://pyinstaller.org/en/stable/usage.html#cmdoption-add-data),
the dot puts the CSV at the bundle’s data root. In the
[Report example above](https://lbliii.github.io/chirp/docs/quality/deployment/desktop/#why-pyinstaller-cannot-find-a-data-file), `resources = ["sample.csv"]` expresses
that choice. Check it before you retire the old build command.

Run this from the Report folder with the `perch` command on your path.

```python
from pathlib import Path
from subprocess import check_output

sample = Path("sample.csv").resolve(strict=True)
plan = check_output(["perch", "build", "--dry-run"], text=True)
lines = [line.strip() for line in plan.splitlines()]
assert any(flag == "--add-data" and value == f"{sample}:."
           for flag, value in zip(lines, lines[1:]))
```

A silent run confirms the planned source and destination for this one
file. If your old destination was a subdirectory, check that directory
before changing how your app opens the file. Only launching the built
app tests the read. If that succeeds but a page fails to load,
[trace the local web request](https://lbliii.github.io/lbliii/python-web-troubleshooting/).

## Experimental Swift host

The `ChirpDesktopHost` Swift package in `desktop/` can open a loopback URL in
WKWebView. Downstream apps, including Sunwell, pin a `perch-v*` tag and add
`desktop/` as a local package. Your app owns the service, authentication, and
the signed bundle. The Python commands above still use PyWebView and
PyInstaller. On macOS:

```sh
swift test --package-path desktop
```
