# MutationResult

Chirp manages htmx 4.0.2 for this task list. Adding or deleting a task updates
the list and count in place. Toggling a task updates the list.

The handlers return `MutationResult`. A partial request gets the rendered
fragments, including any out-of-band updates. A result with no fragments would
send `HX-Redirect`. With JavaScript disabled, the add form submits a native POST
and follows a 303 redirect back to the list.

## Run

```bash
PYTHONPATH=src python examples/standalone/mutation_result/app.py
```

## Test

```bash
pytest examples/standalone/mutation_result
```
