# Todo

A persistent todo list backed by `chirp.data` and SQLite. `Page` negotiates the
same template into a full page for normal navigation or the `todo_list` block
for managed htmx 4 requests. Mutations use `FormAction` for focused htmx fragments and
a 303 redirect for plain form posts; `ValidationError` keeps inline errors in
the same block. The add form also works with JavaScript disabled. It posts
with a hidden CSRF field and keeps the entered text when validation fails.
The htmx actions send the session's CSRF token in a request header, including
the toggle and delete buttons.

## Run

```bash
pip install "bengal-chirp[sessions]"
PYTHONPATH=src python examples/standalone/todo/app.py
```

## Test

```bash
pytest examples/standalone/todo/
```

This is stage 1 of the
[full-application journey](../../../site/content/docs/tutorials/full-application-journey.md).
