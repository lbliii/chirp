---
title: "Create a macOS app with chirp new --desktop"
description: "Generate a new project, run a native window with bundled htmx assets and inspect the Perch build plan."
draft: false
weight: 45
lang: en
type: doc
tags: [deployment, desktop, macos, packaging]
keywords: [chirp new --desktop, perch, offline assets, bundle id]
category: guide
nav_title: "Build a desktop app with Chirp"
---

Starting with an existing app? [Configure Perch for that project](../desktop/). To create a new app, use the desktop scaffold below.

`chirp new myapp --desktop` writes a project that opens in a native window
with `chirp desktop run` and prints a macOS bundle plan with
`chirp desktop build --dry-run`. The same commands are `perch run` and
`perch build`. The window serves Chirp's pinned htmx files from the app.
It does not load them from a CDN.

```bash
chirp new myapp --desktop
cd myapp
uv python install 3.14t
uv sync --locked
uv run chirp check app:app --profile desktop
uv run chirp desktop run
```

`--desktop --ai` is a streaming chat. The reply is local until you set
`CHIRP_LLM`. `--desktop --stream` is the simulated token demo in the same
kind of window. `--desktop` does not combine with `--minimal`, `--sse`,
`--shell` or `--skill`, and it does not combine
`--ai` and `--stream` in one command.

## What the project contains

| Path | Role |
| --- | --- |
| `app.py` | Chirp app with `managed_assets="bundle"` |
| `templates/` | The page. Text only: no icon sits next to a label |
| `pyproject.toml` | `[tool.perch]` with `app`, `name`, and `bundle-id` |
| `icons/` | Placeholder directory. Add a 1024x1024 PNG before setting `icon` |
| `tests/test_app.py` | ASGI tests through `TestClient` |
| `smoke.py` | `verify(window)` for `chirp desktop build --smoke smoke.py` |
| `AGENTS.md` | Notes for a coding agent editing this app |
| `.python-version` | `3.14t`, the free-threaded interpreter uv will use |

`requires-python` stays `>=3.14,<3.15`. uv rejects a `t` selector in that
field, so the pin lives in `.python-version`. `[tool.uv] python-preference`
is `only-managed`.

## User data

The page shows the directory from `chirp.packaging.user_data_dir`. On macOS
that is `~/Library/Application Support/<bundle-id>`. The helper does not
create the directory. The notes form creates it on save. Do not write next
to the source tree or inside the `.app`.

## Check and package

`chirp check app:app --profile desktop` fails the project when a template
has a literal external script URL. `chirp desktop build --dry-run` prints
the PyInstaller plan on Linux and macOS. A real `.app` is built only on
macOS. Signing stays in `desktop/RELEASING.md`.

If a file opens in development but disappears from the Mac app,
[compare its PyInstaller data mapping in two Perch plans](/chirp/docs/quality/deployment/desktop/#why-pyinstaller-cannot-find-a-data-file).
See [[docs/quality/deployment/desktop|Perch]] for the full command reference.

## Bring an existing app

[Package an existing Chirp app for macOS](/chirp/docs/quality/deployment/desktop/)
to use your current project, inspect the bundle plan and check which
resources ship with the window.
