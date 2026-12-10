# Ollama Chat

Talk to a local LLM that can call tools — with a live activity dashboard.

This example connects [Chirp](https://github.com/llane/chirp) to
[Ollama](https://ollama.com), giving you a chat interface where the model
can manage notes, tell the time, and do math. Tool calls flow through
Chirp's `ToolRegistry` and light up the activity panel in real-time via
Server-Sent Events.

## What it demonstrates

- **Token-by-token streaming** — assistant response streams via SSE with a blinking cursor
- **`@app.tool()`** — register Python functions as callable tools
- **Agent loop** — multi-turn tool calling via `AgentRun` + `LLM("ollama:…")`
- **`ToolEventBus` + SSE** — tool calls stream live to the activity panel
- **Stream toggle** — switch between streaming and instant mode in the UI
- **htmx 4.0.2** — Chirp loads the pinned core, compatibility, and SSE scripts
- **Per-worker httpx client** — free-threading safe HTTP via `ContextVar`

## Setup

### 1. Install Ollama

```bash
# macOS
brew install ollama

# Linux / other
# See https://ollama.com/download
```

### 2. Pull the model

```bash
ollama pull llama3.2
```

### 3. Start Ollama

```bash
ollama serve
```

### 4. Run the app

```bash
# From the chirp repo root
PYTHONPATH=src python examples/standalone/ollama/app.py
```

Open [http://localhost:8000](http://localhost:8000) and start chatting.

If Ollama is down, or it is up but has no models, the page says what to run
(`ollama serve` or `ollama pull llama3.2:3b`) and disables Send until a model
is installed. When `llama3.2:3b` is not installed, the picker and the chat
request use the smallest installed model (`/api/tags` `size`), not whichever
one Ollama listed first. Sending a message shows `Loading <model>…`
immediately, then `Thinking…` and any reasoning tokens the model streams. A
failed or timed-out request is an error in the transcript.
`OLLAMA_TIMEOUT` is the chat timeout in seconds (default 600).

### Desktop window

The same `app` object can open in a macOS window. `[tool.chirp-desktop]` in
this directory's `pyproject.toml` points `chirp-desktop` at `app:app`. A desktop
launch calls `prepare_assets`, which sets `htmx_asset_prefix` so Chirp serves
the pinned bundle from the app. `python app.py` leaves that prefix unset and
still uses the CDN. The template also emits `desktop_htmx()` when the desktop
host registers it; `data-chirp="htmx"` keeps that from adding a second copy.
Build commands, the dry-run plan, and what a Linux checkout cannot verify are in
[prototypes/chirp_desktop/README.md](../../../prototypes/chirp_desktop/README.md).

## Tools available to the model

| Tool | What it does |
|------|-------------|
| `add_note(text, tag)` | Save a note with an optional tag |
| `list_notes()` | List all saved notes |
| `search_notes(query)` | Search notes by substring |
| `get_current_time()` | Current date and time (UTC) |
| `calculate(expression)` | Evaluate a math expression |

Try asking things like:

- "What time is it?"
- "Remember to buy groceries"
- "What's 42 * 17 + 3?"
- "What notes do I have?"

## Architecture

```mermaid
sequenceDiagram
    participant Browser
    participant Chirp
    participant Ollama

    Browser->>Chirp: POST /chat
    Chirp-->>Browser: SSE user bubble and assistant placeholder

    Chirp->>Ollama: POST /v1/chat/completions (tool round)
    Ollama-->>Chirp: tool_calls

    Note over Chirp: AgentRun → ToolRegistry.call_tool()<br>→ ToolEventBus.emit()
    Chirp-->>Browser: SSE /feed (activity panel lights up)

    Chirp->>Ollama: POST /v1/chat/completions (stream)
    Ollama-->>Chirp: tokens
    Chirp-->>Browser: SSE tokens on the same POST response
    Chirp-->>Browser: done event closes the chat stream
```

`AgentRun` owns the tool loop. `ToolRegistry.call_tool()` dispatches the tool,
publishes the activity event, and returns the result for the next LLM round.
Conversation history lives in `InMemoryConversationStore`.

When streaming is enabled, the htmx SSE extension requests `text/event-stream`
on `POST /chat`. The route returns an `EventStream` from the submitted message.
It sends the user bubble first, then targets the assistant bubble with token
fragments rendered as `<hx-partial>` swaps. The form's `hx-sse:close="done"`
closes the response stream when the server emits `done`. The activity panel
keeps its own connection to `/feed` through `hx-sse:connect`.

With streaming off, `POST /chat` returns the user bubble and
`Loading <model>…`. That node loads the complete Markdown reply from
`GET /chat/complete`, or an error if the request fails.

## Testing

Tests mock Ollama HTTP at the transport layer — no running server needed:

```bash
python -m pytest examples/standalone/ollama/test_app.py -v
```

The Chromium test uses a stubbed model and local copies of the pinned htmx
assets. It verifies that the user bubble appears while the POST is still
open and that tool activity uses a single `/feed` connection.

```bash
uv run --group browser playwright install chromium --only-shell
uv run --group browser pytest examples/standalone/ollama/test_browser.py -v
```
