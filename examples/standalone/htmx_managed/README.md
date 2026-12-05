# Chirp-managed htmx

`AppConfig(htmx=True)` loads Chirp’s default htmx 4.0.2 bundle before
`</body>` on full-page responses. The counter template declares
`hx-post="/increment"`, and the handler returns the named `counter` fragment
for the browser to swap into `#counter`.

```bash
PYTHONPATH=src python examples/standalone/htmx_managed/app.py
```

Open [the counter](http://127.0.0.1:8000/) and click Increment. The count
updates in place. View source to see the injected scripts.

Run the separate rollback app from the same example directory:

```bash
cd examples/standalone/htmx_managed
uv run python -c 'from app import rollback_app; rollback_app.run()'
```

Open [the rollback demo](http://127.0.0.1:8000/baseline). This app sets
`htmx_version="2.0.10"` and its template loads the matching core and standalone
SSE extension in order. It exercises a fragment with an out-of-band update,
boosted navigation, and a named `message` event followed by the `close` event.

```bash
uv run pytest examples/standalone/htmx_managed/
```

The browser tests serve the exact pinned script bytes from local fixtures.
