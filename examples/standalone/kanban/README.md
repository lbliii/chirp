# Kanban

A full-featured task board with auth, sessions, CSRF protection, htmx updates,
and SSE-driven activity. Chirp loads the managed htmx client. Moves update the
two affected columns in place so an editor on another card keeps its draft.
Changing filters replaces the board subscription, so subsequent live moves
keep the selected filters.

## Run

```bash
PYTHONPATH=src python examples/standalone/kanban/app.py
```

## Test

```bash
pytest examples/standalone/kanban/
```
