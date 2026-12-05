# Reactive Tasks

A shared task board using Chirp’s managed htmx 4.0.2 bundle and server-sent events.
Each tab keeps its draft in the add-task input while the server updates the list,
task count, last-updated time, and viewer count.

## Try it with two tabs

Start the example from the repository root.

```sh
PYTHONPATH=src python examples/standalone/reactive_tasks/app.py
```

1. Open the board in two tabs and wait for both to show **2 viewing**.
2. Type a draft in the second tab and select some of its text.
3. Add a task in the first tab. Both lists and count badges update. Return to the
   second tab to see the draft and selection still in place.
4. Toggle a task, then close the second tab. The first tab shows **1 viewing**.

## How updates reach each tab

The server generates an origin ID each time it renders a board page. That page
uses the same ID for its mutation requests and its SSE subscription. An add,
toggle, or delete returns the list directly to the tab that made the request,
with out-of-band updates for the count and timestamp.

The handler also emits a `ChangeEvent` with the page’s origin. `reactive_stream()`
skips that change on the matching subscription. For the other tabs, the
`DependencyIndex` maps the changed `tasks` path to three template blocks.
Chirp sends each block as an HTML partial targeting its existing element.

Each page opens one stream from an empty connection element. The add form and
the live regions sit outside that element. Task updates leave the form in place,
and a presence change updates only the viewer count.

## Verify

```sh
uv sync --group dev --group browser
uv run playwright install chromium
uv run pytest examples/standalone/reactive_tasks -q
```

The HTTP and SSE tests cover the response fragments, validation, and contract
metadata. The Chromium test opens two tabs and checks actual list updates and
the draft’s input, value, and selection.
