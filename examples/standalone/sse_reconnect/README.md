# SSE Reconnect

This example uses Chirp’s managed htmx 4 SSE runtime to append deploy cards to
a live feed. If the connection drops before the feed finishes, htmx retries
the request with the last SSE event ID in its `Last-Event-ID` header.

The app owns the event log and decides what to replay. A fresh connection
receives the entire log. On retry, the app reads `Last-Event-ID` from the
request and sends only the events with IDs greater than that cursor. Chirp
relays the stream without keeping a replay buffer.

The `sse_scope` macro connects to `/events` and appends unnamed HTML events to
`#deploy-feed`. The app renders each card with `app.render(...)` and wraps the
HTML in an `SSEEvent` so it can set the wire-level `id:` field. When the log is
drained, Chirp emits the configured `close` event and htmx stops retrying.

See [the Last-Event-ID recovery RFC](../../../docs/rfcs/007-sse-last-event-id-recovery.md)
for the recovery contract.

## Run

```bash
PYTHONPATH=src python examples/standalone/sse_reconnect/app.py
```

Open the address printed by the server. To try recovery, interrupt the
connection after a card arrives and restore it before reloading the page.
Set `SSE_DELAY=3` when starting the server to give yourself more time between
cards.

## Test

```bash
uv run pytest examples/standalone/sse_reconnect -q
```
