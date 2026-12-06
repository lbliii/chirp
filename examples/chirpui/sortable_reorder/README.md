# Sortable List Reorder

Build and reorder recipe steps with native HTML drag-and-drop, Alpine, and
Chirp-managed htmx 4.0.2.

## Run

```bash
pip install "bengal-chirp[ui]"
PYTHONPATH=src python examples/chirpui/sortable_reorder/app.py
```

## How it works

- chirp-ui's `sortable_list` and `sortable_item` provide the drag affordances.
  Alpine tracks the dragged index on the list and uses an entry counter on
  each item to keep the drop indicator stable over child elements.
- A drop sets the indexes on a hidden form and calls `requestSubmit()`. htmx
  submits that form with its CSRF token. The returned `OOB` response refreshes the
  list, preview, and step count while leaving any draft in the Add form intact.
- Removing a step uses the same response. Adding a step replaces the recipe
  region and clears the submitted form. Add and Remove also submit as native
  forms when JavaScript is disabled.
