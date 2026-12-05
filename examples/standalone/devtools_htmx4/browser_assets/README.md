# Browser test assets

These files allow Playwright to exercise the exact scripts linked by rendered
pages. The tests check their SHA-256 digests before use.

- `4.0.2/` contains the core, compatibility, and SSE scripts from the
  `htmx.org@4.0.2` npm release.
- `2.0.10/` contains the core script from the `htmx.org@2.0.10` npm release.
- `sse-2.2.2/` contains `sse.js` from the `htmx-ext-sse@2.2.2` npm release.

Each directory includes the license from its npm package.
