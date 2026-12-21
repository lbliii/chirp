---
title: "Install bengal-chirp and optional Python dependencies"
description: "Create a Python environment, install Chirp and choose the extras for forms, sessions or testing."
draft: false
weight: 10
lang: en
type: doc
tags: [installation, setup]
keywords: [install, pip, uv, extras, forms, sessions, auth, testing]
category: onboarding
nav_title: "Installation"
---

## Prerequisites

Use Python 3.14 or later. Both standard and [[docs/about/thread-safety|free-threaded]]
builds work. In your project directory, create and activate a virtual environment.

```bash
python -m venv .venv
source .venv/bin/activate
```

In Windows PowerShell, activate it with `.venv\Scripts\Activate.ps1` instead.

## Install

```bash
python -m pip install bengal-chirp
```

In an existing uv project, use `uv add bengal-chirp` and run Python with `uv run python`.
For a macOS window or app bundle, see [[docs/quality/deployment/desktop|Perch]].

## Verify

```bash
python -c "import chirp; print(chirp.__version__)"
```

Once you see a version, [[docs/get-started/search|run the search page]] with the
base package. For a login form and dashboard, [[docs/get-started/quickstart|install the starter extras and generate a project]].

## Optional extras

Choose the extras required by your application.

| Extra | Provides | Install |
|-------|----------|---------|
| `forms` | [[docs/build-apps/forms-data/forms-validation|Multipart form parsing]] (file uploads) | `uv add "bengal-chirp[forms]"` |
| `sessions` | Signed cookie sessions ([[docs/quality/deployment/auth-hardening|hardening guide]]) | `uv add "bengal-chirp[sessions]"` |
| `auth` | Argon2 password hashing | `uv add "bengal-chirp[auth]"` |
| `testing` | The [[docs/quality/testing/test-client|test client]] (httpx transport) | `uv add "bengal-chirp[testing]"` |

```bash
# Common starting set for a full-stack app
uv add "bengal-chirp[forms,sessions,testing]"
```

:::{dropdown} All optional extras
| Extra | Provides | Pulls in |
|-------|----------|----------|
| `forms` | Multipart form parsing (file uploads) | `python-multipart` |
| `sessions` | Signed cookie sessions | `itsdangerous` |
| `auth` | Argon2 password hashing | `argon2-cffi` |
| `testing` | Test client transport | `httpx` |
| `data-pg` | [[docs/build-apps/forms-data/database|PostgreSQL access]] | In-tree pure-Python pelt driver (no extra dependency) |
| `ai` | LLM streaming over raw HTTP | `httpx` |
| `markdown` | Markdown rendering with syntax highlighting | `patitas[syntax]` |
| `config` | Load config from a local `.env` file | `python-dotenv` |
| `redis` | Redis-backed sessions and rate limiting | `redis` |
| `all` | The common extras together | `forms` + `sessions` + `auth` + `testing`/`ai` + `data-pg` + `markdown` |

SQLite needs no extra — it ships in the standard library as `sqlite3`. The `all`
extra leaves out `config` and `redis`. Add either separately if needed. Install several at once with a comma list:
`uv add "bengal-chirp[forms,auth,data-pg]"`.
:::

:::{dropdown} Working on Chirp itself?
Clone the repository and let `uv` resolve the development dependencies the same
way CI does:

```bash
git clone https://github.com/lbliii/chirp.git
cd chirp
uv sync --group dev
uv run pytest -q --tb=short
```
:::

## CLI commands

After installation the `chirp` command is available:

| Command | Description |
|---------|-------------|
| `chirp new <name>` | Scaffold an auth-ready project with filesystem pages, static assets, and tests |
| `chirp new <name> --minimal` | Scaffold a minimal single-file project |
| `chirp new <name> --shell` | Scaffold with a persistent app shell (topbar + sidebar) |
| `chirp new <name> --sse` | Scaffold with SSE boilerplate (`EventStream`, `sse_scope`) |
| `chirp new <name> --desktop` | Scaffold a native-window project with offline assets |
| `chirp dev <app>` | Development server with browser reload on template/CSS changes |
| `chirp run <app>` | Start the server (e.g. `chirp run myapp:app`) |
| `chirp check <app>` | [[docs/quality/contracts-debugging/categories|Validate hypermedia contracts]] from the command line |
| `chirp check <app> --warnings-as-errors` | Exit non-zero on contract warnings (CI gate) |
| `chirp check <app> --coverage` | Show route/template contract coverage counters |
| `chirp check <app> --deploy` | Run checks at production severity (implies `--warnings-as-errors`) |
| `chirp routes <app>` | Print the registered route table |
| `chirp freeze <app> <output>` | Render routes to static HTML files |
| `chirp security-check <app>` | Audit app config against the security checklist |
| `chirp makemigrations --db <url> --schema <module>` | Generate a schema migration from model changes |
| `chirp migrate --db <url> --migrations-dir <dir>` | Apply pending schema migrations (one-shot deploy job) |

See the [[docs/reference/cli|CLI reference]] for full flag details.

## Next steps

[[docs/get-started/search|Run the search page]] · [[docs/get-started/quickstart|Generate a project]]
