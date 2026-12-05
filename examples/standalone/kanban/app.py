"""Kanban Board — full-featured task board with auth and live updates.

Demonstrates Chirp's htmx ergonomics (OOB multi-fragment swaps, SSE
live updates, inline editing) alongside Kida template features that
aren't showcased in the other examples: pattern matching, optional
chaining, null coalescing, embed, component imports, scoped variables,
and a dozen+ built-in filters.

Auth layer shows how ``SessionMiddleware`` + ``AuthMiddleware`` compose
with everything else.  Three demo accounts (Alice, Bob, Carol) share a
single board — the logged-in user's cards are highlighted.

Demonstrates:
- ``SessionMiddleware`` + ``AuthMiddleware`` setup
- ``login()`` / ``logout()`` helpers with ``@login_required``
- ``current_user()`` template global for identity-aware rendering
- ``OOB`` for multi-target updates (source column + dest column + stats)
- ``EventStream`` with simulated live activity from "other users"
- ``Fragment`` / ``Page`` for full-page vs partial rendering
- ``ValidationError`` for 422 form errors
- Thread-safe in-memory storage with ``threading.Lock``
- Kida component templates with ``{% from ... import %}``, ``{% embed %}``,
  ``{% match %}``, ``{% def %}``, ``{{ ?.  }}``, ``{{ ?? }}``, and more

Run:
    python app.py
"""

import asyncio
import os
import random
import threading
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from chirp import (
    OOB,
    App,
    AppConfig,
    EventStream,
    Fragment,
    Page,
    Redirect,
    Request,
    Template,
    ValidationError,
    get_user,
    is_safe_url,
    login,
    login_required,
    logout,
)
from chirp.http.forms import form_or_errors, form_values
from chirp.middleware.auth import AuthConfig, AuthMiddleware
from chirp.middleware.csrf import CSRFConfig, CSRFMiddleware
from chirp.middleware.sessions import SessionConfig, SessionMiddleware
from chirp.middleware.static import StaticFiles
from chirp.security.passwords import hash_password, verify_login

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"

# ---------------------------------------------------------------------------
# User model + in-memory "database"
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class User:
    """Minimal user model — satisfies chirp's User protocol."""

    id: str
    name: str
    password_hash: str
    is_authenticated: bool = True


# Lazy-init demo password hash to avoid running argon2/scrypt on every import
# (saves ~200ms+ per test module reload).
_demo_hash: str | None = None


def _get_demo_hash() -> str:
    global _demo_hash
    if _demo_hash is None:
        _demo_hash = hash_password("password")
    return _demo_hash


_users: dict[str, User] | None = None


def _get_users() -> dict[str, User]:
    global _users
    if _users is None:
        h = _get_demo_hash()
        _users = {
            "alice": User(id="alice", name="Alice", password_hash=h),
            "bob": User(id="bob", name="Bob", password_hash=h),
            "carol": User(id="carol", name="Carol", password_hash=h),
        }
    return _users


async def load_user(user_id: str) -> User | None:
    """Load a user by ID — called by AuthMiddleware on each request."""
    return _get_users().get(user_id)


# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

config = AppConfig(template_dir=TEMPLATES_DIR, worker_mode="async", htmx=True)
app = App(config=config)

app.add_middleware(StaticFiles(directory=STATIC_DIR, prefix="/static"))
_secret = os.environ.get("SESSION_SECRET_KEY", "dev-only-not-for-production")

app.add_middleware(SessionMiddleware(SessionConfig(secret_key=_secret)))
app.add_middleware(AuthMiddleware(AuthConfig(load_user=load_user)))
app.add_middleware(CSRFMiddleware(CSRFConfig()))

# ---------------------------------------------------------------------------
# Column definitions
# ---------------------------------------------------------------------------

COLUMNS: list[tuple[str, str]] = [
    ("backlog", "Backlog"),
    ("in_progress", "In Progress"),
    ("review", "Review"),
    ("done", "Done"),
]

COLUMN_IDS: set[str] = {col_id for col_id, _ in COLUMNS}

# Adjacent columns for move validation
_ADJACENT: dict[str, list[str]] = {
    "backlog": ["in_progress"],
    "in_progress": ["backlog", "review"],
    "review": ["in_progress", "done"],
    "done": ["review"],
}

PRIORITIES: list[str] = ["high", "medium", "low"]

# ---------------------------------------------------------------------------
# Data model — frozen for free-threading safety
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Task:
    id: int
    title: str
    description: str
    status: str
    priority: str
    assignee: str | None
    tags: tuple[str, ...]
    created_at: str


@dataclass(frozen=True, slots=True)
class TaskForm:
    """Form binding for creating a new task."""

    title: str
    description: str = ""
    status: str = "backlog"
    priority: str = "medium"
    assignee: str = ""
    tags: str = ""


@dataclass(frozen=True, slots=True)
class EditTaskForm:
    """Form binding for editing an existing task."""

    title: str
    description: str = ""
    priority: str = "medium"
    assignee: str = ""
    tags: str = ""


# ---------------------------------------------------------------------------
# In-memory storage — thread-safe for free-threading
# ---------------------------------------------------------------------------

_tasks: list[Task] = []
_lock = threading.Lock()
_next_id = 1

_SEED: list[dict] = [
    {
        "title": "Design landing page",
        "description": "Create mockups for the new marketing site with responsive layouts",
        "status": "done",
        "priority": "high",
        "assignee": "Alice",
        "tags": ("design", "frontend"),
    },
    {
        "title": "Set up CI pipeline",
        "description": "Configure GitHub Actions for test, lint, and deploy stages",
        "status": "done",
        "priority": "medium",
        "assignee": "Bob",
        "tags": ("devops",),
    },
    {
        "title": "Implement auth flow",
        "description": "Session-based login with password hashing and CSRF protection",
        "status": "review",
        "priority": "high",
        "assignee": "Carol",
        "tags": ("backend", "security"),
    },
    {
        "title": "Write API docs",
        "description": "Document all public endpoints with request/response examples",
        "status": "review",
        "priority": "medium",
        "assignee": None,
        "tags": ("docs",),
    },
    {
        "title": "Add search indexing",
        "description": "Full-text search across content using SQLite FTS5",
        "status": "in_progress",
        "priority": "high",
        "assignee": "Alice",
        "tags": ("backend", "search"),
    },
    {
        "title": "Dashboard charts",
        "description": "Render analytics charts with server-side SVG generation",
        "status": "in_progress",
        "priority": "medium",
        "assignee": "Bob",
        "tags": ("frontend", "analytics"),
    },
    {
        "title": "Rate limiting middleware",
        "description": "Token bucket rate limiter for API endpoints",
        "status": "backlog",
        "priority": "medium",
        "assignee": "Carol",
        "tags": ("backend", "security"),
    },
    {
        "title": "Dark mode toggle",
        "description": "CSS custom properties with localStorage persistence and OS preference detection",
        "status": "backlog",
        "priority": "low",
        "assignee": None,
        "tags": ("frontend", "design"),
    },
    {
        "title": "Database migrations",
        "description": "Schema versioning with forward and rollback support",
        "status": "backlog",
        "priority": "high",
        "assignee": None,
        "tags": ("backend", "devops"),
    },
    {
        "title": "Performance profiling",
        "description": "Identify bottlenecks in the rendering pipeline under load",
        "status": "backlog",
        "priority": "low",
        "assignee": "Alice",
        "tags": ("backend",),
    },
]


def _seed() -> None:
    global _next_id
    with _lock:
        now = datetime.now(UTC)
        for i, data in enumerate(_SEED):
            _tasks.append(
                Task(
                    id=_next_id,
                    title=data["title"],
                    description=data["description"],
                    status=data["status"],
                    priority=data["priority"],
                    assignee=data["assignee"],
                    tags=data["tags"],
                    created_at=(now.replace(minute=i * 5 % 60)).strftime("%H:%M"),
                )
            )
            _next_id += 1


_seed()


# ---------------------------------------------------------------------------
# Storage helpers
# ---------------------------------------------------------------------------


def _get_tasks() -> list[Task]:
    with _lock:
        return list(_tasks)


def _get_task(task_id: int) -> Task | None:
    with _lock:
        for t in _tasks:
            if t.id == task_id:
                return t
        return None


def _add_task(
    title: str,
    description: str,
    status: str,
    priority: str,
    assignee: str | None,
    tags: tuple[str, ...],
) -> Task:
    global _next_id
    with _lock:
        task = Task(
            id=_next_id,
            title=title,
            description=description,
            status=status,
            priority=priority,
            assignee=assignee,
            tags=tags,
            created_at=datetime.now(UTC).strftime("%H:%M"),
        )
        _next_id += 1
        _tasks.append(task)
        return task


def _update_task(task_id: int, **fields: str | tuple[str, ...] | None) -> Task | None:
    with _lock:
        for i, t in enumerate(_tasks):
            if t.id == task_id:
                updated = replace(t, **fields)
                _tasks[i] = updated
                return updated
        return None


def _delete_task(task_id: int) -> bool:
    with _lock:
        before = len(_tasks)
        _tasks[:] = [t for t in _tasks if t.id != task_id]
        return len(_tasks) < before


def _tasks_by_column(tasks: list[Task] | None = None) -> dict[str, list[Task]]:
    """Group tasks into columns. Returns a dict with all column IDs as keys."""
    if tasks is None:
        tasks = _get_tasks()
    board: dict[str, list[Task]] = {col_id: [] for col_id, _ in COLUMNS}
    for task in tasks:
        board.setdefault(task.status, []).append(task)
    return board


def _random_move() -> tuple[Task, str] | None:
    """Pick a random task and move it to an adjacent column. Returns (task, old_status)."""
    with _lock:
        if not _tasks:
            return None
        task = random.choice(_tasks)
        adjacent = _ADJACENT.get(task.status, [])
        if not adjacent:
            return None
        new_status = random.choice(adjacent)
        old_status = task.status
        updated = replace(task, status=new_status)
        idx = _tasks.index(task)
        _tasks[idx] = updated
        return (updated, old_status)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _validate_task(title: str, status: str, priority: str) -> dict[str, list[str]]:
    """Validate task fields. Returns a dict of errors (empty = valid)."""
    errors: dict[str, list[str]] = {}
    if not title.strip():
        errors.setdefault("title", []).append("Title is required.")
    elif len(title) > 200:
        errors.setdefault("title", []).append("Title must be 200 characters or less.")
    if status not in COLUMN_IDS:
        errors.setdefault("status", []).append(f"Invalid status: {status}")
    if priority not in PRIORITIES:
        errors.setdefault("priority", []).append(f"Invalid priority: {priority}")
    return errors


# ---------------------------------------------------------------------------
# Shared context helpers
# ---------------------------------------------------------------------------


def _filters(request: Request) -> dict[str, list[str]]:
    return {name: request.query.get_list(name) for name in ("priority", "assignee", "tag")}


def _request_filters(request: Request) -> dict[str, list[str]]:
    return parse_qs(request.headers.get("x-board-filters", ""))


def _filtered_tasks(tasks: list[Task], filters: dict[str, list[str]]) -> list[Task]:
    priority = filters.get("priority", [])
    assignees = filters.get("assignee", [])
    tags = set(filters.get("tag", []))
    return [
        task
        for task in tasks
        if (not priority or task.priority in priority)
        and (not assignees or task.assignee in assignees)
        and (not tags or tags.intersection(task.tags))
    ]


def _board_context(filters: dict[str, list[str]] | None = None) -> dict:
    """Build the standard context for board rendering."""
    tasks = _get_tasks()
    if filters is None:
        filters = {"priority": [], "assignee": [], "tag": []}
    query = urlencode(filters, doseq=True)
    return {
        "board": _tasks_by_column(_filtered_tasks(tasks, filters)),
        "columns": COLUMNS,
        "all_tasks": tasks,
        "active_filters": filters,
        "filter_query": query,
        "events_url": f"/events?{query}" if query else "/events",
    }


def _column_fragment(column_id: str, tasks: list[Task] | None = None) -> Fragment:
    """Render a single column fragment for OOB swaps."""
    if tasks is None:
        tasks = _get_tasks()
    column_tasks = [t for t in tasks if t.status == column_id]
    column_name = dict(COLUMNS).get(column_id, column_id)
    return Fragment(
        "board.html",
        "column_block",
        column_id=column_id,
        column_name=column_name,
        tasks=column_tasks,
    )


def _stats_fragment(tasks: list[Task] | None = None) -> Fragment:
    """Render the stats bar fragment for OOB swaps."""
    if tasks is None:
        tasks = _get_tasks()
    return Fragment("board.html", "header_stats", all_tasks=tasks)


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------


@app.route("/login", name="login")
def login_page():
    """Show the login form."""
    return Template("login.html", error="", users=_get_users())


@app.route("/login", methods=["POST"], name="login.submit")
async def do_login(request: Request):
    """Handle login form submission."""
    form = await request.form()
    username = form.get("username", "").strip().lower()
    password = form.get("password", "")

    user = _get_users().get(username)
    # verify_login burns a decoy hash for an unknown user so the unknown-user
    # and wrong-password paths take comparable time (no enumeration oracle).
    if verify_login(password, user.password_hash if user else None):
        login(user)
        next_url = request.query.get("next", "/")
        if not is_safe_url(next_url):
            next_url = "/"
        return Redirect(next_url)

    return Template("login.html", error="Invalid username or password", users=_get_users())


@app.route("/logout", methods=["POST"], name="logout")
def do_logout():
    """Log out and redirect to login."""
    logout()
    return Redirect(app.url_for("login"))


# ---------------------------------------------------------------------------
# Board routes (all protected)
# ---------------------------------------------------------------------------


@app.route("/", name="index")
@login_required
def index(request: Request):
    """Full board page or board fragment depending on htmx request."""
    ctx = _board_context()
    return Page("board.html", "board", **ctx)


@app.route("/tasks", methods=["POST"], name="tasks.add")
@login_required
async def add_task(request: Request):
    """Add a task — returns OOB (column + stats) or ValidationError."""
    result = await form_or_errors(
        request,
        TaskForm,
        "board.html",
        "add_form",
        columns=COLUMNS,
    )
    if isinstance(result, ValidationError):
        return result

    f = result
    assignee = f.assignee or get_user().name
    tags = tuple(t.strip() for t in f.tags.split(",") if t.strip())

    errors = _validate_task(f.title, f.status, f.priority)
    if errors:
        return ValidationError(
            "board.html",
            "add_form",
            errors=errors,
            columns=COLUMNS,
            form=form_values(f),
        )

    _add_task(f.title, f.description, f.status, f.priority, assignee, tags)
    tasks = _get_tasks()
    visible_tasks = _filtered_tasks(tasks, _request_filters(request))
    return OOB(
        _column_fragment(f.status, visible_tasks),
        _stats_fragment(tasks),
    )


@app.route("/tasks/{task_id}", name="tasks.card")
@login_required
def view_task(task_id: int):
    """Restore a single task card when an editor is canceled."""
    task = _get_task(task_id)
    if task is None:
        return ("Task not found", 404)
    return Fragment("board.html", "task_card_block", task=task)


@app.route("/tasks/{task_id}/edit", name="tasks.edit")
@login_required
def edit_task(task_id: int):
    """Return the inline edit form for a task card."""
    task = _get_task(task_id)
    if task is None:
        return ("Task not found", 404)
    return Fragment("task_form.html", "edit_form", task=task)


@app.route("/tasks/{task_id}", methods=["PUT"], name="tasks.save")
@login_required
async def save_task(request: Request, task_id: int):
    """Save an edited task — returns OOB (card + stats) or ValidationError."""
    task = _get_task(task_id)
    if task is None:
        return ("Task not found", 404)

    result = await form_or_errors(
        request,
        EditTaskForm,
        "task_form.html",
        "edit_form",
        task=task,
    )
    if isinstance(result, ValidationError):
        return result

    f = result
    assignee = f.assignee or None
    tags = tuple(t.strip() for t in f.tags.split(",") if t.strip())

    errors = _validate_task(f.title, task.status, f.priority)
    if errors:
        return ValidationError(
            "task_form.html",
            "edit_form",
            errors=errors,
            task=task,
        )

    updated = _update_task(
        task_id,
        title=f.title,
        description=f.description,
        priority=f.priority,
        assignee=assignee,
        tags=tags,
    )
    if updated is None:
        return ("Task not found", 404)

    tasks = _get_tasks()
    visible_tasks = _filtered_tasks(tasks, _request_filters(request))
    card_update = Fragment("board.html", "task_card_block", task=updated, oob=True)
    if updated not in visible_tasks:
        card_update = _column_fragment(updated.status, visible_tasks)
    return OOB(card_update, _stats_fragment(tasks))


@app.route("/tasks/{task_id}/move/{new_status}", methods=["POST"], name="tasks.move")
@login_required
def move_task(request: Request, task_id: int, new_status: str):
    """Move a task to a different column — returns OOB for both columns + stats."""
    if new_status not in COLUMN_IDS:
        return ("Invalid status", 400)

    task = _get_task(task_id)
    if task is None:
        return ("Task not found", 404)

    old_status = task.status
    if new_status == old_status:
        return ("Already in that column", 400)

    _update_task(task_id, status=new_status)
    tasks = _get_tasks()

    visible_tasks = _filtered_tasks(tasks, _request_filters(request))
    return OOB(
        _column_fragment(old_status, visible_tasks),
        _column_fragment(new_status, visible_tasks),
        _stats_fragment(tasks),
    )


@app.route("/tasks/last-deleted", referenced=True)
@login_required
def last_deleted_task():
    """Return the undo surface after a delete notification.

    The demo does not persist deleted tasks for undo yet, so the target clears
    itself when the taskDeleted event fires.
    """
    return ""


@app.route("/tasks/{task_id}", methods=["DELETE"], name="tasks.delete")
@login_required
def delete_task_route(request: Request, task_id: int):
    """Delete a task — returns updated column + stats with HX-Trigger."""
    task = _get_task(task_id)
    if task is None:
        return ("Task not found", 404)

    column = task.status
    _delete_task(task_id)
    tasks = _get_tasks()

    visible_tasks = _filtered_tasks(tasks, _request_filters(request))
    return (
        OOB(
            _column_fragment(column, visible_tasks),
            _stats_fragment(tasks),
        ),
        200,
        {"HX-Trigger": "taskDeleted"},
    )


@app.route("/filter", name="filter")
@login_required
def filter_board(request: Request):
    """Filter the board by priority, assignee, or tag."""
    return Fragment("board.html", "board", **_board_context(_filters(request)))


@app.route("/events", referenced=True)
@login_required
def events(request: Request):
    """SSE endpoint — simulates live task movement from other users.

    Every few seconds, picks a random task and moves it to an adjacent
    column. Pushes OOB fragments for both affected columns and the
    stats bar, just like user-initiated moves.
    """

    filters = _filters(request)

    async def generate():
        while True:
            result = _random_move()
            if result is not None:
                moved_task, old_status = result
                tasks = _get_tasks()

                visible_tasks = _filtered_tasks(tasks, filters)
                yield _column_fragment(old_status, visible_tasks)
                yield _column_fragment(moved_task.status, visible_tasks)
                yield _stats_fragment(tasks)

            # Staggered updates: 1-4s between ticks
            await asyncio.sleep(random.uniform(1.0, 4.0))

    return EventStream(generate())


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app.run()
