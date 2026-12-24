# verify-chirp feature map

Maintained verification source for Chirp, organized by persona. Each persona has a deterministic pass/fail check (`scripts/verify/persona_checks.py <persona>`) and an advisory critique rubric that never blocks on its own.

## Isolation and safety

- Use dedicated ports (`8775`, `8776`, `8785`, `8786`). Never touch port `8140`.
- Store proof artifacts in `.verify-artifacts/<persona>/<run-id>/` (gitignored).
- Never drive a server this verification run did not start; stop servers by the PID started.

## Driving conventions

- Run example apps with `PYTHONPATH=.` from the app directory.
- Prefer `name`, `id`, labels, and response headers (`x-chirp-render-intent`, `hx-retarget`) over DOM positions.
- Use Playwright Chromium through `async_playwright`; wait for `load` plus element state, never `networkidle`.
- Work on temp copies of examples and scaffolds.

## Proof and skip reporting

- Record persona, commit SHA, command, and artifact path with every proof.
- Report skipped or unproven surfaces explicitly.

## Feature entry contract

Each persona feature file starts with an H1 title and one-paragraph summary, followed by exactly four H2 sections: `Sub-features`, `How to get to it (user POV)`, `Driving it with <harness>`, `Gotchas`.

## Personas

- [App developer](./developer.md) - scaffold, CLI inspection, dev server, login, error pages, dev reload. Proven.
- [End user](./end-user.md) - rendered pages, htmx search, no-JS, forms, sessions, CSRF. Proven.
- [Operator / maintainer](./operator.md) - security headers, cookies, deploy audits, security suites. Proven.
- [Downstream consumer](./downstream.md) - public API contract and Furatena ci-fast tests against this chirp. Proven.
