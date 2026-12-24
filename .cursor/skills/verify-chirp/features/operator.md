# Operator / maintainer

The person who configures, secures, and deploys a Chirp app, and the maintainer who watches Chirp's security posture.

## Sub-features

- `SecurityHeadersMiddleware` (X-Frame-Options, X-Content-Type-Options, Referrer-Policy, CSP).
- `SessionMiddleware` signed cookies and flags; `CSRFMiddleware`.
- `chirp security-check` and `chirp check --deploy`.
- Allowed hosts, HSTS, CSP nonces, secret key configuration.

## How to get to it (user POV)

Run `examples/standalone/production`, inspect response headers, and run `chirp security-check app:app` and `chirp check app:app --deploy` before deploying.

## Driving it with persona_checks.py

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py operator --port 8786
~~~

Starts a copy of the production example, records response headers to `headers.json`, captures both audit commands, and runs the CSRF, sessions, security headers, and security audit test suites.

## Gotchas

- Observed on b2508da1: `chirp security-check` on `examples/standalone/production` reports "secret_key is empty" although the example sets the secret on `SessionConfig(secret_key=...)`; it exits 1. `TODO(lawrence):` confirm whether `security-check` should read the session middleware's secret.
- `chirp check --deploy` on the same example reports "3 errors · 3 warnings" (`allowed_hosts` is `*`, missing CSP nonce for framework inline scripts, plus warnings). Pre-existing example posture; recorded, not gated.
- Port 8785 was in use by another agent during setup; 8786 is the operator default.
