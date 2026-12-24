# Plume visual editor (prototype)

A visual editor for Plume route trees, built as a Chirp app. It is the v1 of the
"hero app" spec: the canvas is the real Plume and Kida render, every click maps to
the exact span of the .plume file that made it, and every change is a small text
splice to that file. The .plume file is the only model; the editor keeps nothing
else.

This folder is a prototype, like [the CSV inspector](../csv_inspector/README.md).
It is not part of the bengal-chirp wheel.

## Run it

From a Chirp checkout with the dev environment, add Plume and tomlkit, then point
the editor at a route tree:

```sh
uv sync
uv pip install "plume-pages @ git+https://github.com/lbliii/plume" tomlkit
cp -R prototypes/plume_editor/sample /tmp/plume-workspace   # edits write to disk
uv run python -m prototypes.plume_editor.app /tmp/plume-workspace/store
```

Open http://127.0.0.1:8077. The components library reads `_components/` next
to the tree; pass `--components DIR` to use another folder.

Tests, with the same environment:

```sh
uv run pytest prototypes/plume_editor -q
```

Without plume-pages installed the tests are reported as skipped.

## What v1 does

- Pick a route; layouts render around it as with plume serve.
- Phone, tablet and desktop widths.
- Click to select. Layers, Properties and Source follow the selection.
- Edit text, attributes and the page title (title goes through tomlkit, so TOML
  comments survive).
- Drag a component from the library onto the canvas: before, after or inside.
- Move (drag the selected element, or the up and down tools), duplicate, delete.
- Undo and redo across files, byte for byte. A file changed by someone else drops
  the history that no longer applies instead of overwriting it.
- plume check problems after every edit.

## How it fits together

| File | Job |
| --- | --- |
| `index.py` | Sections, HTML tags and Kida bodies with character spans. Adds `data-plume-at` marks for the editor's render only. |
| `patches.py` | Splices, inverse splices, hash checks, atomic multi-file writes, history. |
| `edits.py` | Each edit as splices. |
| `worker.py` | The render worker. Runs alone with `python -I`, takes file text, returns HTML and plume check issues. |
| `client.py` | Starts the worker with an empty environment, under `sandbox-exec` with no network on macOS, with a time limit and a memory cap, and caches replies by content hash. |
| `workspace.py` and `app.py` | The open tree and the Chirp routes. |
| `static/` | The shell and the one canvas script. |

## Stand-ins until upstream support lands

| Stand-in here | What replaces it |
| --- | --- |
| The editor scans @layout for tags and Kida bodies itself. | Kida: end positions on every node (or a span API) and a public, stable lexer and parser. |
| The editor adds `data-plume-at` to start tags before Kida compiles. Def calls and outputs get no marks. | Kida: an editor render mode that marks def calls, slots and outputs with their source spans. Plume: that mode exposed on `RouteTree.render`. |
| Components are snippet files in `_components/` beside the tree, copied in on insert. | Plume: `_components/` inside the tree, skipped as a route folder and resolved as defs, so an insert becomes a def call. Kida: def lookup across files for Plume's sandbox. |
| The worker writes the text it gets to a temp folder to use `RouteTree.load`. | Plume: render a route tree from files held in memory. |
| A watchdog thread ends the worker when its peak memory passes the cap. | Kida: default caps on output size, recursion depth and render time in the sandbox. |
| The page reloads its frame after each edit, and polls for outside changes. | Chirp: hot reload for .plume edits and an SSE push. |
