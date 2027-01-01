---
name: verify-chirp-developer
description: Verify Chirp from the app developer persona - chirp new scaffold, routes, check diagnostics, dev server, login/sessions in the scaffold, 404 and template error pages, and dev-reload over SSE.
---

# Verify Chirp - App Developer Persona

The developer writes a Chirp app: scaffolds it, runs `chirp dev`, edits templates, and reads diagnostics and error pages.

## Deterministic check (pass/fail gate)

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py developer --port 8775 --run-id <run-id>
~~~

Checks (14 on `upstream/main` b2508da1):
1. `chirp --version` runs.
2. `chirp new demo` creates `app.py`.
3. `chirp routes app:app` lists `/login` and `/dashboard`.
4. `chirp check app:app` reports "No errors".
5. `GET /` on `chirp dev` returns 200.
6. Anonymous `/dashboard` redirects (302) to `/login?next=...`.
7. `GET /login` renders a `_csrf_token`.
8. Login with the scaffold's printed credentials `admin` / `password` redirects to `/dashboard`.
9. Signed-in `/dashboard` returns 200.
10. Unknown route returns 404.
11. Breaking `pages/login/page.html` (unclosed `{% if %}`) makes `/login` return 5xx with the Kida error page.
12. Restoring the template recovers 200.
13. `chirp dev` injects the dev-reload client (copy of the `search` example).
14. Editing a template pushes `event: reload` on `/__chirp__/dev-reload`.

Evidence: `.verify-artifacts/developer/<run-id>/` (`report.md`, `check.txt`, `routes.txt`, `404.html`, `template-error.html`, `dev-reload.sse`, server logs).

## Advisory critique rubric (report only, not a gate)

- **First five minutes:** does `chirp new` output tell the developer how to run and log in? Are scaffold warnings from `chirp check` actionable?
- **Error pages:** does the debug error page name the template, line, and fix? Is it readable, or buried in framework internals?
- **Reload loop:** does a template save reload the browser promptly, and does the app recover after fixing a template error without a restart?
- **Diagnostics:** do `chirp check` messages name the file, line, and remediation?
- **Return types:** can a route return `StreamingResponse` or `FileResponse` without a negotiation `TypeError`?

See [../features/developer.md](../features/developer.md).
