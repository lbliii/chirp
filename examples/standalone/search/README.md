# Search

A GET-driven book search example with Chirp-managed htmx 4. Typing, changing
the genre or sort order, and submitting the form send all three fields in
the query string. htmx updates the results and pushes the URL while leaving
the controls in place. Opening or reloading that URL, or moving through
browser history, restores the search fields and results through the same
GET route and template.

## Run

```bash
PYTHONPATH=src python examples/standalone/search/app.py
```

## Test

```bash
uv run pytest examples/standalone/search/ -q
```
