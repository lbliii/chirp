---
title: Chirp Desktop
description: Run a Chirp app in a macOS window and build an app bundle with the desktop prototype.
draft: false
weight: 50
lang: en
type: doc
tags: [deployment, desktop, macos, packaging]
keywords: [chirp-desktop, bengal-chirp-desktop, pywebview, pyinstaller, wkwebview]
category: guide
---

Chirp serves the usual HTTP application, including routes, rendered pages, and
assets. Chirp Desktop is an independently installable companion in
`prototypes/chirp_desktop` in the Chirp repository. Its distribution name is
`bengal-chirp-desktop`, its Python import is `chirp_desktop`, and its CLI is
`chirp-desktop`.

The macOS prototype starts the app on a loopback HTTP address and opens it in a
PyWebView window. The optional build extra uses PyInstaller to package the app
as a double-clickable `.app`. Each finished app owns its display name, bundle
identifier, signing and notarization, and application-specific native actions
such as a save dialog.

## Install from a pinned revision

On macOS with uv and Python 3.14 or later, use the following `pyproject.toml`
for an app that exposes `app` in `app.py`. Merge these settings into the
existing tables if your project already has a manifest. Add any template or
static directories your app needs to `resources` before building.

```toml
[project]
name = "my-app"
version = "0.1.0"
requires-python = ">=3.14"
dependencies = [
    "bengal-chirp==0.11.1",
    "bengal-chirp-desktop[build]==0.1.0.dev0",
]

[tool.uv.sources]
bengal-chirp = { git = "https://github.com/lbliii/chirp.git", rev = "3db9d42edf6337d4a3936a98ed85e9ffffeb2299" }
bengal-chirp-desktop = { git = "https://github.com/lbliii/chirp.git", rev = "3db9d42edf6337d4a3936a98ed85e9ffffeb2299", subdirectory = "prototypes/chirp_desktop" }

[tool.chirp-desktop]
app = "app:app"
name = "My App"
bundle-id = "com.example.myapp"
```

`[project].dependencies` declares which packages and versions the app needs.
`[tool.uv.sources]` tells uv where to resolve them. The Git URL points to the
public repository, `rev` pins the full commit, and `subdirectory` selects the
desktop package within that checkout. The core package resolves from the root
of the same commit. uv records the resolved sources and versions in `uv.lock`.

A Git pin gives early adopters a reproducible dependency while the prototype
evolves. Tools such as pip ignore uv's source table and need their own source
configuration. Running `pip install bengal-chirp-desktop` against PyPI will
find no release.

## Open and build

From the app directory, run:

```bash
uv sync
uv run chirp-desktop run --project .
uv run chirp-desktop build --project . --dry-run
uv run chirp-desktop build --project .
```

Close the window opened by `run` before proceeding to the build. The dry run
prints the bundle plan. The build writes `dist/My App.app`. The build extra can
be omitted if you only need to open the app locally.

For configuration details, an entry point that handles native actions, and the
prototype's current verification coverage, see the
[Chirp Desktop prototype README](https://github.com/lbliii/chirp/tree/3db9d42edf6337d4a3936a98ed85e9ffffeb2299/prototypes/chirp_desktop).

## Experimental Swift host

A macOS app can opt into the `ChirpDesktopHost` Swift package from a pinned
local Chirp checkout. The library opens an app-supplied loopback URL in a
WKWebView. The app provides its own executable and handles service startup and
bundle assembly. The `chirp-desktop run` and `chirp-desktop build` commands
continue to use PyWebView.

Publishing `bengal-chirp-desktop` separately on PyPI is proposed once the
consumer contract and release workflow stabilize.
