# Chirp Design Principles

Chirp is a framework, so "design" covers the developer experience and the HTML that Chirp apps send to browsers. Grounded in `docs/philosophy.md`, `docs/product-positioning.md`, `docs/htmx-patterns.md`, `docs/error-handling.md`, and the standalone examples.

## Rendering model

- **One template, named blocks.** A template with named blocks is the interface for full pages, fragments, OOB swaps, SSE payloads, and Suspense blocks (`docs/philosophy.md`).
- **Return types express intent.** `Page`, `Fragment`, `OOB`, `EventStream`, `Suspense`, `ValidationError`, and `FormAction` declare what the browser gets; the framework negotiates.
- **The browser is the framework.** Prefer native HTML and CSS (`<dialog>`, `<details>`, forms) and progressive enhancement; htmx adds swaps, Alpine handles local state.

## Developer experience

- Diagnostics (`chirp check`, debug error pages) should name the file, line, and remediation. The debug template error page shows the Kida error code, template path, and line.
- `chirp dev` reloads the browser on template/CSS changes over SSE.
- Scaffolds from `chirp new` should boot and teach current secure patterns.

## End-user experience

- Live updates should keep focus and avoid layout jumps (the search example keeps focus in the input after a swap).
- Pages should remain usable without JavaScript (the search example works as a full-page GET).
- Validation errors should appear next to their fields and keep the page's layout and styling. Observed on b2508da1: the signup example's 422 re-render loses its layout and CSS (see verify-chirp features/end-user.md).
- Form controls should have associated labels (the search example's inputs lack them, per `chirp dev` warnings).

## Verification requirement

Run the persona checks in `.cursor/skills/verify-chirp/SKILL.md` for changes to rendering, returns, htmx/SSE, forms, sessions, security, CLI, or scaffolds, and review screenshots critically against `upstream/main`.

## Open design questions

- `TODO(lawrence):` Confirm the intended visual baseline for framework debug pages and default error pages.
- `TODO(lawrence):` Confirm accessibility targets (labels, landmarks) that examples and scaffolds must meet.
