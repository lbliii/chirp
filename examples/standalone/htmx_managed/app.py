"""A counter with Chirp-managed htmx and an isolated htmx 2 rollback demo."""

from pathlib import Path
from threading import Lock

from chirp import App, AppConfig, EventStream, Fragment, Page, SSEEvent, Template

TEMPLATES_DIR = Path(__file__).parent / "templates"

# Chirp supplies the default htmx bundle for the counter.
config = AppConfig(template_dir=TEMPLATES_DIR, htmx=True)
app = App(config=config)

rollback_app = App(
    AppConfig(
        template_dir=TEMPLATES_DIR.parent / "rollback_templates",
        htmx=True,
        htmx_version="2.0.10",
        sse_close_event="close",
    )
)

# Each demo keeps its own counter for the lifetime of the process.
_state = {"count": 0}
_rollback_state = {"count": 0}
_counter_lock = Lock()


@app.route("/")
def index():
    """Render the page shell. Chirp injects htmx before </body>."""
    with _counter_lock:
        return Template("counter.html", count=_state["count"])


@app.route("/increment", methods=["POST"])
def increment():
    """Bump the counter and return just the updated counter block.

    htmx swaps this fragment into ``#counter`` — no full page reload. The page
    never declares an htmx ``<script>``; Chirp's Mode A injection is what makes
    the ``hx-post`` on the button work at all.
    """
    with _counter_lock:
        _state["count"] += 1
        return Fragment("counter.html", "counter", count=_state["count"])


@rollback_app.route("/baseline")
def baseline():
    """Render the browser baseline for htmx 2.0.10 and its SSE extension."""
    with _counter_lock:
        return Template(
            "baseline.html",
            count=_rollback_state["count"],
            panel="home",
            status="ready",
            status_oob="",
        )


@rollback_app.route("/baseline/increment", methods=["POST"])
def baseline_increment():
    """Return one normal fragment plus an out-of-band status update."""
    with _counter_lock:
        _rollback_state["count"] += 1
        count = _rollback_state["count"]
    return Fragment("baseline.html", "counter", count=count, status_oob=f"count {count}")


@rollback_app.route("/baseline/boosted")
def baseline_boosted():
    """Return the target block selected by boosted navigation."""
    with _counter_lock:
        count = _rollback_state["count"]
    return Page("baseline.html", "panel", panel="boosted", count=count, status="ready")


@rollback_app.route("/baseline/events", referenced=True)
def baseline_events():
    """Emit one deterministic event that proves SSE extension provisioning."""

    async def events():
        yield SSEEvent(event="message", data='<span id="sse-connected">connected</span>')

    return EventStream(events())


if __name__ == "__main__":
    app.run()
