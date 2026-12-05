"""Replay missed deploy events from an application-owned SSE log."""

import asyncio
import os
from pathlib import Path

from chirp import App, AppConfig, EventStream, Fragment, SSEEvent, Template

TEMPLATES_DIR = Path(__file__).parent / "templates"
EVENT_DELAY = float(os.environ.get("SSE_DELAY", "1.5"))

config = AppConfig(
    template_dir=TEMPLATES_DIR,
    worker_mode="async",
    htmx=True,
    sse_close_event="close",
)
app = App(config=config)

# A production app would query its own event store for IDs past the client cursor.
_EVENT_LOG = (
    {"id": 1, "title": "Deploy queued", "message": "Build #481 entered the queue."},
    {"id": 2, "title": "Deploy started", "message": "Rolling out to staging."},
    {"id": 3, "title": "Tests green", "message": "All 312 checks passed."},
    {"id": 4, "title": "Promoted", "message": "Staging promoted to production."},
    {"id": 5, "title": "Healthy", "message": "Production traffic nominal."},
)


def _events_after(last_seen_id: int) -> tuple[dict, ...]:
    """Return the application events after the client cursor."""
    return tuple(event for event in _EVENT_LOG if event["id"] > last_seen_id)


def _parse_last_event_id(raw: str | None) -> int:
    """Turn the raw Last-Event-ID header into the app's cursor.

    The header is an opaque string controlled by the client, so the app
    validates it. A fresh tab (no header) or garbage starts from 0 — the
    client receives the full log.
    """
    if raw is None:
        return 0
    try:
        return int(raw)
    except ValueError:
        return 0


@app.route("/")
def index():
    """Render the feed page shell."""
    return Template("feed.html")


@app.route("/events", referenced=True)
def events(request):
    """Read the reconnect cursor and stream the remaining deploy events."""
    last_seen_id = _parse_last_event_id(request.headers.get("last-event-id"))

    async def generate():
        for event in _events_after(last_seen_id):
            # SSEEvent carries the reconnect cursor alongside the rendered HTML.
            html = app.render(
                Fragment(
                    "feed.html",
                    "deploy_event",
                    event_id=event["id"],
                    title=event["title"],
                    message=event["message"],
                )
            )
            yield SSEEvent(data=html, id=str(event["id"]))
            await asyncio.sleep(EVENT_DELAY)

    return EventStream(generate())


if __name__ == "__main__":
    app.run()
