---
name: verify-chirp-operator
description: Verify Chirp from the operator/maintainer persona - security headers, CSP, session cookie flags, chirp security-check and chirp check --deploy output, and the CSRF/session/security test suites.
---

# Verify Chirp - Operator / Maintainer Persona

The operator configures and deploys a Chirp app and relies on secure defaults.

## Deterministic check (pass/fail gate)

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py operator --port 8786 --run-id <run-id>
~~~

Checks (6 on `upstream/main` b2508da1), against a copy of `examples/standalone/production`:
1. `x-frame-options: DENY`.
2. `x-content-type-options: nosniff`.
3. `referrer-policy` present.
4. `content-security-policy` present with `frame-ancestors`.
5. Session cookie is `HttpOnly`.
6. `tests/test_csrf.py tests/test_sessions.py tests/test_security_headers.py tests/test_security_audit.py` pass.

`chirp security-check` and `chirp check --deploy` output is captured in the report notes, not gated, because the production example currently reports findings (see features/operator.md).

Evidence: `.verify-artifacts/operator/<run-id>/` (`report.md`, `headers.json`, `security-check.txt`, `check-deploy.txt`, `security-tests.txt`).

## Advisory critique rubric (report only, not a gate)

- **Audit accuracy:** does `chirp security-check` reflect the app's real configuration? Observed: it reports "secret_key is empty" for the production example although the secret is set on `SessionConfig`.
- **Deploy readiness:** do `--deploy` findings name the exact setting and fix?
- **Safe defaults:** are cookies, CSRF, and headers fail-closed in production?

See [../features/operator.md](../features/operator.md).
