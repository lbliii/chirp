# App developer

A Python developer building a Chirp app: creating a project, inspecting routes and contracts, running the dev server, logging in to the scaffold, and fixing template errors while the browser reloads.

## Sub-features

- `chirp new` scaffold (pages-based app with login and dashboard).
- `chirp routes`, `chirp check`, `chirp --version`.
- `chirp dev` dev server with reload and browser reload over SSE (`/__chirp__/dev-reload`).
- Sessions, CSRF, and login in the scaffold.
- 404 responses and Kida template error pages in debug.

## How to get to it (user POV)

`chirp new demo && cd demo`, then `PYTHONPATH=. chirp dev app:app`, open `http://127.0.0.1:8000/login`, sign in with `admin` / `password`, edit a page template and watch the browser reload.

## Driving it with persona_checks.py

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py developer --port 8775
~~~

Scaffolds into a temp dir, runs the CLI commands, starts `chirp dev` on the given port, walks the login flow over HTTP, breaks and restores `pages/login/page.html`, then edits `templates/search.html` in a copy of the search example while listening to the dev-reload SSE stream.

## Gotchas

- The scaffold uses `pages/` (e.g. `pages/login/page.html`), not `templates/`.
- On b2508da1, `chirp check` on the scaffold reports "No errors · 3 warnings"; warnings are not failures.
- The scaffold debug error page for a broken template names the template path, line, and the Kida error code (`K-PAR-001`) with a suggested fix.
