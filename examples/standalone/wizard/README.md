# Wizard

A multi-step checkout-style form flow with session-persisted progress. Each step
validates independently, forward navigation is guarded, back navigation retains
state, and confirmation clears the stored session data.

Chirp-managed htmx boosts the standard forms and links. Each step and its
progress indicator render together, so boosted navigation and validation
replace the same part of the page. With JavaScript disabled, form errors render
as full pages and successful step submissions redirect with HTTP 303. Once an
order is confirmed, revisiting its former review or confirmation URL with an
empty session restarts at Personal Information. If a new order has only
personal information, revisiting Review takes the user to Shipping.

## Run

```bash
PYTHONPATH=src python examples/standalone/wizard/app.py
```

## Test

```bash
pytest examples/standalone/wizard/
```
