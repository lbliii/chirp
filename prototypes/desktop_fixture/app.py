"""Small Chirp app for the frozen desktop smoke.

The page renders a Kida template, posts one form, and exposes one SSE
event. It does not call Ollama. ``chirp-desktop smoke`` launches the
frozen build with ``--service``; this module does not open a window.
"""

from __future__ import annotations

import sys
from pathlib import Path

from chirp import App, AppConfig, EventStream, Request, SSEEvent, Template

PAGE_MARKER = "desktop-smoke-ready"
SSE_MARKER = "desktop-smoke-event"


def _template_dir() -> Path:
    """Find the bundled templates, including PyInstaller's macOS layout."""
    here = Path(__file__).resolve().parent
    candidates = [here / "templates"]
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        executable = Path(sys.executable).resolve().parent
        roots = []
        if isinstance(meipass, str) and meipass:
            roots.append(Path(meipass))
        roots.extend(
            [
                executable,
                executable / "_internal",
                executable.parent / "Resources",
                executable.parent / "Frameworks",
                executable.parent / "Frameworks" / "_internal",
            ]
        )
        candidates.extend(root / "templates" for root in roots)
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    looked = ", ".join(str(path) for path in candidates)
    raise FileNotFoundError(
        "The desktop smoke fixture could not find templates/index.html. Looked in " + looked + "."
    )


config = AppConfig(
    template_dir=_template_dir(),
    static_dir=None,
    htmx=True,
    worker_mode="async",
)
app = App(config=config)


def _page(note: str) -> Template:
    return Template("index.html", marker=PAGE_MARKER, note=note)


@app.route("/")
def index() -> Template:
    return _page("")


@app.route("/note", methods=["POST"], referenced=True)
async def note(request: Request) -> Template:
    form = await request.form()
    return _page(str(form.get("note", "")))


@app.route("/events", referenced=True)
def events() -> EventStream:
    async def generate():
        yield SSEEvent(data=SSE_MARKER, event="status")

    return EventStream(generate())
