---
name: verify-chirp
description: End-to-end verification of Chirp (bengal-chirp web framework) across four personas - app developer, end user of a Chirp app, operator/maintainer, and downstream consumer (Furatena). Use before merging changes to routing, rendering, returns, htmx/SSE, forms, sessions, CSRF, security headers, CLI, scaffolds, or the public API.
---

# Verify Chirp

Project-local verification skill for Chirp, organized by persona. Each persona has two layers:

1. **Deterministic pass/fail checks:** real CLI runs, real HTTP flows, and Playwright Chromium journeys against loopback servers, driven by one helper script.
2. **Advisory critique rubric:** what that persona would find confusing, slow, unsafe, or broken. Reported as commentary, never a silent merge blocker.

Chirp is a framework, so most "users" are developers. The personas come from the code: the CLI and scaffolds (`chirp new/dev/check/routes`), the rendered hypermedia responses apps send to browsers, the security middleware and deploy checks, and the public and submodule API that downstream packages such as Furatena import.

## Persona skills (nested)

- **App developer (scaffold, CLI, dev server, reload, error pages):** [developer/SKILL.md](developer/SKILL.md) - proven end to end.
- **End user of a Chirp app (rendered pages, htmx swaps, no-JS, forms/validation):** [end-user/SKILL.md](end-user/SKILL.md) - proven end to end.
- **Operator / maintainer (security headers, sessions, CSRF, deploy checks):** [operator/SKILL.md](operator/SKILL.md) - proven end to end.
- **Downstream consumer (public API contract, Furatena against this chirp):** [downstream/SKILL.md](downstream/SKILL.md) - proven end to end.

Feature map index: [features/README.md](features/README.md).

## Merge bar

- **BLOCKER (holds merge):** any deterministic check fails; a route that should render returns 4xx/5xx (except intentional 404/422/403 cases); CSRF or session protections stop rejecting; security headers disappear; htmx fragment negotiation breaks; the no-JS path stops working; a public API or downstream (Furatena) test fails; uncaught browser page errors; a route that returns a public response object (`Response`, `StreamingResponse`, `FileResponse`) fails negotiation; `import chirp` loads `importlib.metadata` before `__version__` is read.
- **FOLLOW-UP (do not hold merge):** advisory critique findings, and pre-existing example-app issues already present on `upstream/main` (record them; don't fix them silently in an unrelated PR).
- **Rendering changes:** for changes that affect how example apps or generated scaffolds render, review the screenshots in the evidence directory critically and compare them against a run on `upstream/main`. Never summarize screenshots as "looks right."

## Launch

- **Environment:** Python 3.14t with `PYTHON_GIL=0` (set by `config/python.env`). In a fresh worktree run `make install`, then `uv sync --group dev --group browser` for Playwright. Chromium is cached under `~/Library/Caches/ms-playwright`.
- **Servers:** the helper starts `chirp dev app:app` (developer; enables browser reload) or `chirp run app:app` (others) with `PYTHONPATH=<app dir>` on `127.0.0.1` and one of ports `8775`, `8776`, `8785`, `8786`. It refuses to start if the port is busy, and never uses port `8140`.
- **Apps driven:** a fresh `chirp new demo` scaffold (developer), and disposable copies of `examples/standalone/search`, `examples/standalone/signup`, and `examples/standalone/production` (tracked files are never edited).

## Doctor

~~~sh
PYTHON_GIL=0 .venv/bin/chirp --version          # expect chirp 0.15.x with kida and pounce versions
git rev-parse --short HEAD
for p in 8775 8776 8785 8786; do lsof -nP -iTCP:$p -sTCP:LISTEN; done   # expect no output before a run
~~~

If a port is busy, find the owner with `lsof`. Other agents may be using it; pass another allowed port with `--port` rather than killing it.

## Drive

~~~sh
make verify-personas                          # developer, end-user, operator
make verify-personas FURATENA=/Users/lbeezr/Developer/furatena   # also downstream incl. Furatena
# or one persona:
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py developer --port 8775
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py end-user  --port 8775
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py operator  --port 8786
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py downstream --furatena /Users/lbeezr/Developer/furatena
~~~

Exit code 0 means every deterministic check passed. Then apply the persona's critique rubric to the evidence.

## Evidence

- `.verify-artifacts/<persona>/<run-id>/` (gitignored): `report.md`, `report.json`, CLI outputs, server logs, saved HTML, SSE capture, and Playwright screenshots.
- Proof standards: drive the real user path (CLI, HTTP, browser), capture the action and resulting state, check side effects (status codes, headers, cookies, redirects), and keep evidence after cleanup.

## Cleanup

- The helper stops each server by the PID it started (its own process group) and removes its temp directories. Evidence stays.
- Never kill by process name (`pkill python`, `pkill chirp`). Never touch port `8140` or PIDs you did not start.

## Helpers

- `scripts/verify/persona_checks.py` - executable; `--help` lists personas and options. `--run-id` names the evidence directory; `--out` overrides it.

## Gotchas

- `chirp dev app:app` needs `PYTHONPATH=.` when run from an example directory; otherwise it fails with `No module named 'app'`.
- The search example's page is `/`, not `/search`.
- Under free-threaded Python, Playwright's sync API can hang; the helper uses `playwright.async_api`.
- `networkidle` never settles while the dev-reload SSE stream (`/__chirp__/dev-reload`) is open; wait for `load` and explicit element state.
- `chirp run` without `--workers` starts one worker per CPU (12 threads locally); fine for checks.
- The signup example's `<input type="email">` triggers native browser validation; use a syntactically valid email (e.g. `bad@example.com`) when you want the server's 422 errors.
- Chromium logs "Failed to load resource: 422" for the expected validation response; the helper treats that one as expected.
- The `chirp new` scaffold renders `pages/login/page.html`, not `templates/login.html`.
- `chirp dev` enables the dev-reload SSE route; `chirp run` does not, even when the app sets `debug=True`.

## Maintenance loop

Run `/maintain-verification-skill` periodically to keep the feature map aligned with new CLI commands, return types, middleware, and downstream consumers.
