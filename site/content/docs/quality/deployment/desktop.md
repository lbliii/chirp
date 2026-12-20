---
title: "Package a Python web app for macOS with Chirp and Perch"
nav_title: "Perch"
description: "Open an existing Chirp app in a Mac window, inspect its bundle plan and build a local app with free-threaded Python 3.14."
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

## Experimental Swift host

The `ChirpDesktopHost` Swift package in `desktop/` can open a loopback URL in
WKWebView. Downstream apps, including Sunwell, pin a `perch-v*` tag and add
`desktop/` as a local package. Your app owns the service, authentication, and
the signed bundle. The Python commands above still use PyWebView and
PyInstaller. On macOS:

```sh
swift test --package-path desktop
```
