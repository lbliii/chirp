# Chirp Product Principles

What "good" means for Chirp, so contributors and coding agents share the same bar. Grounded in `README.md`, `docs/philosophy.md`, `docs/product-positioning.md`, `docs/public-api.md`, and `SECURITY.md`.

## What Chirp is

Chirp (published as `bengal-chirp`) is a hypermedia-native Python web framework for interactive, server-rendered HTML pages, targeting Python 3.14+ free-threading. Its promise, from `docs/product-positioning.md`: "One template. Every interaction. Checked before deploy." One named-block Kida template serves full navigation, htmx fragment swaps, streamed HTML, and SSE updates; typed return values declare the response; `chirp check` validates route, block, and target relationships before deployment. It runs on Pounce and is a dependency of Furatena (`bengal-chirp[forms,sessions]>=0.15.3,<0.16`). Chirp is alpha.

## Core priorities (in order)

1. **Correctness first, then performance.** Response negotiation (full page vs fragment vs OOB vs stream), contract checks, sessions, CSRF, and security headers must be right before they are fast.
2. **Hypermedia stays checked.** Route, block, target, and SSE wiring should be verifiable with `chirp check` rather than left to convention (`docs/philosophy.md`, "Contracts, not conventions").
3. **Secure defaults.** CSRF with sessions, signed HttpOnly cookies, and security headers are part of the product, not opt-in extras.
4. **Downstream stability.** Changes to public or widely imported submodule APIs need changelog fragments and, for stable names, migration notes (`docs/public-api.md`).

## Non-goals (from docs/philosophy.md)

- Not a REST API framework, not a Django replacement, not a static site generator, not opinionated about databases.

## Merge bar

- **BLOCKER:** any deterministic check in `.cursor/skills/verify-chirp/SKILL.md` fails; broken rendering or negotiation; weakened CSRF/session/header protections; public API or downstream (Furatena) test failures.
- **FOLLOW-UP:** advisory critique findings and pre-existing issues already on `upstream/main`.

## Open product questions

- `TODO(lawrence):` Confirm whether `ValidationError` returned for a plain (non-htmx) form POST should render the full page with its layout. The signup example's 422 response is the bare form fragment.
- `TODO(lawrence):` Confirm whether `chirp security-check` should consider a secret configured on `SessionConfig` rather than only `AppConfig.secret_key`.
- `TODO(lawrence):` Define latency budgets for dev reload and htmx fragment responses, if any should gate merges.
