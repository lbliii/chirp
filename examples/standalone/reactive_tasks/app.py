"""Reactive Task Board — live updates via ReactiveBus + SSE.

Demonstrates Chirp's reactive system: when one browser tab mutates data,
all other connected tabs update automatically via Server-Sent Events.
No polling. No client-side JavaScript beyond htmx.

Four reactive blocks update in real time:
  - task_list:   the full list of tasks
  - task_count:  a badge showing the total count
  - last_update: a timestamp of the most recent change
  - presence_count: connected viewers for the board scope

Run:
    python app.py

Then open two browser tabs to the same URL and add/toggle tasks in one
— the other tab updates within a second.
"""

import asyncio
import threading
import time
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from chirp import OOB, App, AppConfig, EventStream, Fragment, Request, Template, ValidationError
from chirp.middleware import SecurityHeadersMiddleware
from chirp.pages.reactive import BlockRef, ChangeEvent, ConnectionInfo, DependencyIndex, ReactiveBus
from chirp.pages.reactive.stream import reactive_stream

TEMPLATES_DIR = Path(__file__).parent / "templates"

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Task:
    id: int
    title: str
    done: bool = False


# ---------------------------------------------------------------------------
# Thread-safe in-memory store
# ---------------------------------------------------------------------------


class TaskStore:
    """Simple thread-safe task store backed by a list."""

    __slots__ = ("_last_update", "_lock", "_next_id", "_tasks")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: list[Task] = [
            Task(id=1, title="Try the reactive demo", done=False),
            Task(id=2, title="Open a second tab", done=False),
            Task(id=3, title="Watch it update", done=False),
        ]
        self._next_id = 4
        self._last_update = ""

    def snapshot(self) -> tuple[list[Task], str]:
        with self._lock:
            return list(self._tasks), self._last_update

    def add(self, title: str) -> Task:
        with self._lock:
            task = Task(id=self._next_id, title=title)
            self._next_id += 1
            self._tasks.append(task)
            self._last_update = time.strftime("%H:%M:%S")
            return task

    def toggle(self, task_id: int) -> Task | None:
        with self._lock:
            for i, t in enumerate(self._tasks):
                if t.id == task_id:
                    toggled = Task(id=t.id, title=t.title, done=not t.done)
                    self._tasks[i] = toggled
                    self._last_update = time.strftime("%H:%M:%S")
                    return toggled
        return None

    def delete(self, task_id: int) -> bool:
        with self._lock:
            before = len(self._tasks)
            self._tasks = [t for t in self._tasks if t.id != task_id]
            if len(self._tasks) == before:
                return False
            self._last_update = time.strftime("%H:%M:%S")
            return True


# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

store = TaskStore()
bus = ReactiveBus()

# Dependency index: maps context paths to template blocks.
dep_index = DependencyIndex()
for block_name in ("task_list", "task_count", "last_update"):
    dep_index.register("tasks", BlockRef(template_name="board.html", block_name=block_name))
dep_index.register("presence", BlockRef(template_name="board.html", block_name="presence_count"))


config = AppConfig(
    template_dir=TEMPLATES_DIR,
    worker_mode="async",
    htmx=True,
    sse_close_event="close",
)
app = App(config=config)
# Secure-by-default: this demo has mutating routes (POST/DELETE), so it ships
# SecurityHeadersMiddleware (clickjacking/MIME-sniffing/referrer hardening) to
# satisfy the security_stack contract. CSRF/Session are required only outside
# development (env-aware), so this dev-focused reactivity demo keeps them off.
app.add_middleware(SecurityHeadersMiddleware())
app.set_contract_check_data("reactive_index", dep_index)
app.set_contract_check_data("reactive_emitted_paths", {"tasks", "presence"})
app.set_contract_check_data("reactive_connection_scopes", {"board"})


def _context() -> dict:
    """Build the current context for reactive re-renders."""
    tasks, last_update = store.snapshot()
    viewers = {connection.session_id for connection in bus.presence("board")}
    return {
        "tasks": tasks,
        "count": len(tasks),
        "last_update": last_update,
        "viewer_count": len(viewers),
    }


def _mutation_response(request: Request) -> OOB:
    """Push the change to peers and update the initiating board directly."""
    bus.emit_sync(
        ChangeEvent(
            scope="board",
            changed_paths=frozenset({"tasks"}),
            origin=request.headers.get("x-board-origin"),
        )
    )
    context = _context()
    return OOB(
        Fragment("board.html", "task_list", **context),
        Fragment("board.html", "task_count", swap="innerHTML", **context),
        Fragment("board.html", "last_update", swap="innerHTML", **context),
    )


def _notify_presence() -> None:
    """Send the updated viewer count to connected boards."""
    bus.emit_sync(
        ChangeEvent(
            scope="board",
            changed_paths=frozenset({"presence"}),
        )
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    """Full page render."""
    return Template("board.html", origin=uuid4().hex, **_context())


@app.route("/tasks", methods=["POST"], name="tasks.add")
async def add_task(request: Request):
    """Add a task and notify all connected clients."""
    form = await request.form()
    title = (form.get("title") or "").strip()
    if not title:
        return ValidationError(
            "board.html",
            "task_list",
            error="Title is required",
            **_context(),
        )
    store.add(title)
    return _mutation_response(request)


@app.route("/tasks/{task_id}/toggle", methods=["POST"], name="tasks.toggle")
def toggle_task(request: Request, task_id: int):
    """Toggle a task's done state."""
    store.toggle(task_id)
    return _mutation_response(request)


@app.route("/tasks/{task_id}", methods=["DELETE"], name="tasks.delete")
def delete_task(request: Request, task_id: int):
    """Delete a task."""
    store.delete(task_id)
    return _mutation_response(request)


@app.route("/events", referenced=True)
def events(request: Request):
    """SSE stream — auto-pushes reactive block updates."""
    origin = request.query.get("origin")
    stream = reactive_stream(
        bus,
        scope="board",
        index=dep_index,
        context_builder=_context,
        origin=origin,
        connection=ConnectionInfo(session_id=origin or uuid4().hex),
        on_disconnect=lambda _scope, _connection: _notify_presence(),
    )

    async def generate():
        async with aclosing(stream.generator) as fragments:
            # The first iteration subscribes before waiting for a bus event.
            asyncio.get_running_loop().call_soon(_notify_presence)
            async for fragment in fragments:
                yield fragment

    return EventStream(generate())


if __name__ == "__main__":
    app.run()
