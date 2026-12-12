# Suspense Dashboard

The initial response paints the dashboard and its loading placeholders. Revenue,
orders, and visitors load concurrently. Each card replaces its placeholder as
its loader finishes.

The orders card also shows pending_region from chirp/status.html, a status
line that names what the card is waiting for. It needs no JavaScript of its own.
The app renders that fixed label once. Importing the macro directly inside
the dashboard would make Chirp wait for all cards before streaming updates,
because an imported macro can read dependencies the scheduler cannot see.

Chirp provisions htmx 4.0.2 through `AppConfig(htmx=True)`. The initial document
streams each resolved card as a template and script pair, so its update can
run while the browser is still reading the response.

## Run

```bash
PYTHONPATH=src python examples/standalone/suspense_dashboard/app.py
```

## Test

```bash
uv run pytest examples/standalone/suspense_dashboard -q
```

The Chromium smoke test uses local, hash-verified htmx assets and holds each
loader until it has checked the current dashboard.
