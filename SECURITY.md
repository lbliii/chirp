# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in Chirp, please report it responsibly.

**Do not open a public GitHub issue for security vulnerabilities.**

Instead, please email: **lbeezr@icloud.com**

You will receive an acknowledgment within 48 hours and a detailed response within 5 business days.

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.3.x   | Yes       |
| 0.2.x   | Yes       |
| < 0.2   | No        |

## Security Features

Chirp includes built-in security features:

- **CSRF protection** via `CSRFMiddleware` (enabled by default with sessions)
- **Security headers** via `SecurityHeadersMiddleware` (X-Frame-Options, X-Content-Type-Options, Referrer-Policy, CSP)
- **Allowed hosts validation** via `AllowedHostsMiddleware`
- **HSTS** auto-enabled in production with TLS
- **CSP nonces** for inline script protection
- **Signed cookie sessions** via `itsdangerous`
- **Security audit** via `chirp security-check`

## Best Practices

1. Always set a strong `secret_key` in production
2. Configure `allowed_hosts` explicitly (do not use `"*"`)
3. Enable HSTS when serving over TLS
4. Use `chirp security-check` in your CI pipeline


## Threat model and agent autonomy boundaries

This section summarizes Chirp's attack surface for contributors and coding agents. It describes existing behavior in `src/chirp/middleware/`, `src/chirp/security/`, and `src/chirp/config.py`; it does not change any security contract.

### Assets

- Session contents and the signing secret (`AppConfig.secret_key` / `SessionConfig.secret_key`, `CHIRP_SECRET_KEY`).
- CSRF tokens, authentication state (`chirp.security`: passwords, passkeys, lockout, permissions).
- Application data reachable through routes, forms, uploads, SSE streams, and MCP surfaces (`chirp --mcp`, `chirp --mcp-http`).

### Trust boundaries and attacker capabilities

- **Remote browsers and HTTP clients** control paths, query strings (including htmx headers such as `HX-Request`), form bodies, cookies, and headers such as `Host`. They must not be able to forge sessions, submit state-changing requests without a CSRF token, inject script through unescaped template output, or read debug details in production.
- **Cross-site attackers** rely on cookies sent with cross-site requests. Session cookies default to `HttpOnly` and `SameSite=lax`; CSRF validation rejects unsafe requests without a valid `_csrf_token` field or `X-CSRF-Token` header (observed: 403 on the signup example).
- **Network position:** `AllowedHostsMiddleware` validates `Host`; the default `allowed_hosts` is `("*",)`, and `chirp check --deploy` flags `*` in production. HSTS is only emitted when configured.
- **Sessions** are signed (`itsdangerous`) and expire after `max_age` (default 24 hours). A tampered cookie is rejected and replaced with a fresh session (observed on the signup example). Signed cookies are readable by the client; do not store secrets in them.
- **Input handling:** request bodies and multipart uploads are capped (`PayloadTooLarge` / 413 above configured limits). Kida autoescape is controlled by `AppConfig.autoescape`; templates that mark content safe bypass it.
- **Debug surfaces:** `chirp dev` enables debug pages, DevTools, and the dev-reload SSE route. Debug output can expose source paths and context; keep it off in production.
- **Supply chain:** releases are published from GitHub releases (`python-publish.yml`). Treat dependency changes as security-relevant.

### What coding agents may do freely

- Read repository files; run `make preflight`, `make lint`, `make ty`, the test suite, and `make verify-personas`.
- Start loopback servers on `8775`, `8776`, `8785`, or `8786` and drive them with Playwright Chromium or HTTP clients.
- Create isolated worktrees and branches, and commit locally.

### What requires explicit owner approval

- Pushing to `main`, force-pushing, merging, publishing to PyPI, or changing repository or ruleset settings.
- Weakening CSRF, session, cookie, CSP, or allowed-hosts defaults, or changing a public security contract.
- Exposing local servers beyond `127.0.0.1`, or sending external messages, issues, or PRs.
