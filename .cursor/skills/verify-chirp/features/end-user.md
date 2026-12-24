# End user

A person using a web app built with Chirp: loading pages, typing into live search, submitting forms, and seeing validation errors, with or without JavaScript.

## Sub-features

- Full-page navigation and htmx fragment swaps from one `Page` return.
- Live search with focus retention and empty states.
- No-JS form submission.
- Forms with sessions and CSRF; 422 validation re-render; success redirect.
- htmx-aware 404 responses.

## How to get to it (user POV)

Run `examples/standalone/search` and type in the search box; run `examples/standalone/signup`, fill the form badly, then correctly.

## Driving it with persona_checks.py and Playwright Chromium

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py end-user --port 8775
~~~

Playwright types into `input[name="q"]` and waits for `#results` text to change; a JS-disabled context loads `/?q=clean`; HTTP checks cover fragment negotiation, htmx 404 headers, cookies, CSRF, and validation; a mobile context submits the signup form.

## Gotchas

- Observed on b2508da1: after an invalid browser submit, the signup example returns 422 with only the `<form>` fragment (499 bytes from the browser vs a 4249-byte styled page), so the user sees an unstyled form without the page heading or layout (`signup-invalid-mobile.png`). Pre-existing; recorded for follow-up, not fixed here. `TODO(lawrence):` confirm whether `ValidationError` on a plain (non-htmx) POST should render the full page with layout.
- Search inputs and selects in the search example have no associated labels (`chirp dev` startup warnings).
- Native email validation blocks submits with malformed emails before the server sees them.
