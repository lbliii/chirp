# Downstream consumer

A package or app that depends on Chirp, most importantly Furatena, which pins `bengal-chirp[forms,sessions]>=0.15.3,<0.16`.

## Sub-features

- Top-level public API (`from chirp import App, AppConfig, Page, Fragment, ...`) and its stability labels in `docs/public-api.md`.
- Cold `import chirp` stays free of `importlib.metadata` until `chirp.__version__` is read.
- Public response objects (`Response`, `FileResponse`, and `chirp.http.response.StreamingResponse`) can be returned from routes.
- Submodule imports used by Furatena (sessions, CSRF, security headers, static files, request/response, errors, testing, dev server).
- Contract suites under `tests/contracts`.
- Furatena's test suite as an integration check.

## How to get to it (user POV)

A downstream maintainer upgrades `bengal-chirp` and runs their own tests; a Chirp maintainer checks the public API snapshot and contract suites before release.

## Driving it with persona_checks.py

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py downstream --furatena /Users/lbeezr/Developer/furatena
~~~

Runs Chirp's public API and contract tests, then builds a temporary detached Furatena worktree at Furatena `origin/main`, swaps in this Chirp checkout, and runs Furatena's `ci-fast` pytest selection.

## Gotchas

- The Furatena worktree is removed afterwards; the Furatena checkout itself is never modified.
- Furatena's `ci-fast` list is read from its Makefile, so it follows Furatena as that list changes.
- Browser tests are excluded (`-m "not browser"`); run Furatena's browser lanes separately when a change affects rendered HTML.
