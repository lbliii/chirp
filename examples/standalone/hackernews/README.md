# Hacker News Live Reader

A live Hacker News front page that pulls real stories from the HN Firebase API.
Chirp provisions managed htmx 4.0.2. Scores and comment counts update in real-time — you'll see numbers flash orange
as they change. Click any story to navigate into a threaded comment view with a
smooth cross-fade transition. The whole thing is server-rendered HTML. Zero
client-side JavaScript beyond htmx.

## What it demonstrates

- **Real API** — `httpx.AsyncClient` consuming the HN Firebase API (free, no auth)
- **EventStream + OOB swaps** — SSE pushes score/comment updates to specific DOM elements
- **Recursive templates** — Comment trees rendered with kida's `{% def %}` (self-calling functions)
- **View Transitions** — Cross-fade when navigating list→detail (scoped to avoid OOB swap flicker)
- **Fragment caching** — `{% cache %}` for the site header
- **Lifecycle hooks** — `@app.on_worker_startup` / `@app.on_worker_shutdown` for HTTP client management (Chirp dispatch for Pounce `pounce.worker.startup`; full freeze → Kida → Pelt warm ordering is documented in [`docs/design/warm-state-startup-protocol.md`](../../../docs/design/warm-state-startup-protocol.md))
- **Multi-worker Pounce** — 4 worker threads with free-threading

## Architecture

```
Browser (htmx + SSE)
    ↓ GET /
Chirp handler
    ↓ Return cached stories from memory
    ↓ Template("hackernews.html", stories=..., page="list")
Browser renders story list, opens SSE connection

SSE loop (every ~5s):
    ↓ httpx GET hacker-news.firebaseio.com/v0/item/{id}.json
    ↓ Compare score/descendants with cached version
    ↓ If changed: yield Fragment("hackernews.html", "story_meta", target="meta-{id}", swap="outerHTML", story=updated)
    ↓ htmx OOB-swaps the matching #meta-{id} div
Browser: score flashes orange, number updates in place

Click story:
    ↓ GET /story/{id} (htmx fragment request)
    ↓ Fetch story + comment tree from HN API (concurrent, depth=2)
    ↓ Render with recursive {% def render_comment(comment, depth) %}
    ↓ View Transition cross-fades the page content
```

## Run

From the repo root:

```bash
uv run python examples/standalone/hackernews/app.py
```

Or from this directory:

```bash
uv run python app.py
```

Open http://127.0.0.1:8000 and watch the scores update.

## What to look for

1. **The orange flash** — Leave the page open. Every few seconds, a story's score
   or comment count will update and briefly flash orange. That's a server-pushed
   HTML fragment replacing the element in place.

2. **Click a story's comment count** — The page cross-fades to a threaded comment
   view. No full page reload, no JavaScript router. Just HTML + CSS View Transitions.

3. **The pulsing "LIVE" badge** — Top-right of the header. Confirms the SSE
   connection is active.

4. **Open DevTools → Network** — Filter by `/events`. You'll see an initial
   `event: ping` (connection confirm), then message-channel frames when scores
   change. That's the server doing the work, not the browser.

## Connection and targets

The `sse_scope("/events")` macro places the managed SSE connection outside
`#main`, so list and detail swaps keep one connection. Each streamed fragment
sets its own `meta-{id}` target and uses an outer HTML swap. On the detail screen
the list target is absent, so an update leaves the detail and comments intact.
The list route reads the latest cached scores when the reader goes back.
