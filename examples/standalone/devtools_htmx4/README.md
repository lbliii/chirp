# DevTools htmx 2/4 lifecycle proof

This supporting example verifies Chirp's browser lifecycle integrations against
five pinned modes across manual and managed apps. The manual app runs htmx
2.0.10, native htmx 4.0.0-beta5, and htmx 4.0.0-beta5 with `htmx-2-compat`.
The managed app inherits Chirp’s htmx 4.0.2 default and also exercises the explicit 4.0.0-beta5 pin.

The server uses typed `Template`, `Fragment`, `OOB`, and `Response` returns from
one template. The Playwright test checks that `window.ChirpHtmxDebug` records a
single request, history action, OOB update, and error per browser action; it
also checks islands mount/cleanup, safe-target processing, View Transitions,
and distinct general-error categories.

The managed app uses the exact public opt-in and injects core, compatibility,
and SSE scripts in that order with one CSP nonce. It exposes configured/live
compatibility metadata through `window.ChirpHtmxDebug.getHtmxCompatibility()`.
The managed suite checks implicit compatibility inheritance, local 422
swaps, broad 500 suppression, main-first OOB processing, explicit DELETE query
data, timeout cancellation, serialized `hx-sync` requests, and
server-authoritative history refetch.
The timing migration proof renders server-derived event names into the target
block, then external nonce-safe JavaScript reads that exact target during
`htmx:before:settle` and `htmx:after:settle`; no removed response header or
JSON side channel is used.
The native SSE proof covers unnamed main HTML, targeted partials, OOB-only
updates, named DOM events, `Last-Event-ID` reconnect, source-element cleanup,
and bounded DevTools metadata on the exact managed bundle. Both preview streams
use empty connection elements with sibling swap targets so compatibility
inheritance cannot open extra connections when streamed HTML is inserted.
The signal browser proof updates two bindings, replaces the sinks and
connection, and confirms one swap after reconnect. The generated SSE example
runs under both 4.0.2 and the explicit 2.0.10 rollback and checks that each opens
and closes a single stream.

Run the server from this directory:

```bash
uv run python app.py
```

The manual browser modes are available at `/`, `/v4`, and `/v4-compat`.
Start the managed 4.0.2 app from the same directory with
`uv run python -c 'from app import preview_app; preview_app.run()'`.
Set `CHIRP_DEVTOOLS_HTMX_VERSION=4.0.0-beta5` to run the managed beta fixture.

The Playwright 4.0.2 regression runs offline. It intercepts the managed script
requests and serves the exact minified bytes from the upstream htmx.org 4.0.2
npm package in `browser_assets/4.0.2/`. The test checks each file's SHA-256.
The package license ships beside the fixtures. [htmx.org package archive](https://registry.npmjs.org/htmx.org/-/htmx.org-4.0.2.tgz) · [Upstream project](https://github.com/bigskysoftware/htmx) · [Fixture license](browser_assets/4.0.2/LICENSE)

The beta cases load their pinned assets from jsDelivr. The generated rollback
control and manual htmx 2 browser case use the packaged 2.0.10 assets.

Run the browser proof after installing Playwright and Chromium:

```bash
uv sync --group dev --group browser
uv run playwright install chromium
uv run pytest test_browser_smoke.py
```
