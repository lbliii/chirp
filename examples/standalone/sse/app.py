"""Live Feed — Server-Sent Events with chirp.

Demonstrates real-time HTML updates: an async generator yields events
that the browser receives over SSE.  Fragment events are rendered via
kida and swapped into the page by htmx — zero client-side JavaScript.

Run:
    python app.py
"""

import asyncio
import os
from pathlib import Path

from chirp import App, AppConfig, EventStream, Fragment, SSEEvent, Template

TEMPLATES_DIR = Path(__file__).parent / "templates"
EVENT_DELAY = float(os.environ.get("SSE_DELAY", "1.5"))

config = AppConfig(
    template_dir=TEMPLATES_DIR, worker_mode="async", htmx=True, sse_close_event="done"
)
app = App(config=config)

# ---------------------------------------------------------------------------
# Sample data — a small sequence of notifications
# ---------------------------------------------------------------------------

_NOTIFICATIONS = [
    {"title": "Welcome", "message": "You are now connected to the live feed."},
    {"title": "Update", "message": "New deployment started."},
    {"title": "Alert", "message": "CPU usage above 90% on worker-3."},
    {"title": "Resolved", "message": "CPU usage back to normal."},
]

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    """Render the feed page shell."""
    return Template("feed.html")


@app.route("/events", referenced=True)
def events():
    """Stream a mix of event types over SSE.

    Yields structured SSEEvent objects and kida Fragment objects,
    demonstrating custom event names and default message-channel fragments.
    """

    async def generate():
        # 1. Lifecycle status event; keep it off the htmx message channel.
        yield SSEEvent(data="connected", event="status")

        await asyncio.sleep(EVENT_DELAY)

        # 2. Structured SSEEvent with custom type and id
        yield SSEEvent(data="heartbeat check", event="status", id="1")

        # 3. Fragment events — rendered HTML pushed to the browser
        for notification in _NOTIFICATIONS:
            await asyncio.sleep(EVENT_DELAY)
            yield Fragment(
                "feed.html",
                "notification",
                title=notification["title"],
                message=notification["message"],
            )

    return EventStream(generate())


if __name__ == "__main__":
    app.run()
