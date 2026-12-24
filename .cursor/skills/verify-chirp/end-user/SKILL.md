---
name: verify-chirp-end-user
description: Verify Chirp from the end user persona - pages rendered by a Chirp app in Playwright Chromium, htmx live search, no-JS fallback, Page full-page vs fragment negotiation, htmx 404 handling, and session/CSRF-backed form validation.
---

# Verify Chirp - End User Persona

The end user only sees what a Chirp app renders in the browser.

## Deterministic check (pass/fail gate)

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py end-user --port 8775 --run-id <run-id>
~~~

Uses port 8775 for `examples/standalone/search` and 8776 for `examples/standalone/signup` (copies in a temp dir). Checks (14 on `upstream/main` b2508da1):
1. Search page loads (200).
2. Typing `clean` updates `#results` via htmx to show "Clean Code".
3. The search input keeps focus after the swap.
4. A no-match query shows the empty state.
5. With JavaScript disabled, `/?q=clean` still shows "Clean Code".
6. `Page` returns `x-chirp-render-intent: full_page` normally and `fragment` for `HX-Request: true`.
7. An htmx 404 carries `hx-retarget: #chirp-error`.
8. Signup sets a `chirp_session` cookie with `HttpOnly` and `SameSite=lax`.
9. POST without a CSRF token is rejected with 403.
10. Invalid signup returns 422 with `.field-error` messages.
11. Valid signup redirects (302) to `/welcome`.
12. A tampered session cookie does not crash the app (200, fresh session).
13. In mobile Chromium (390x844), a bad submit shows the server validation errors.
14. No unexpected page or console errors.

Evidence: `.verify-artifacts/end-user/<run-id>/` (`report.md`, `search-*.png`, `signup-invalid-mobile.png`, `signup-invalid.html`, `console-errors.txt`).

## Advisory critique rubric (report only, not a gate)

- **Feedback:** do swaps feel immediate, keep focus, and avoid layout jumps?
- **Errors:** are validation errors placed next to their fields, readable, and shown inside the styled page? Observed on b2508da1: the signup example's 422 re-render is the bare form fragment without its layout or CSS (see features/end-user.md).
- **No-JS:** does the page stay usable and understandable without JavaScript?
- **Mobile:** do forms fit 390px wide without horizontal overflow?

See [../features/end-user.md](../features/end-user.md).
