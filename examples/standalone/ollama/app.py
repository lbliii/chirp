"""Ollama Chat — talk to a local LLM that can call tools.

A chat UI where you talk to llama3.2 running on Ollama. The model has
access to chirp tools (notes, time, calculator) and its tool calls
stream live to an activity panel via SSE. The assistant's response
streams token-by-token for a real-time typing effect.

Uses framework primitives: ``LLM``, ``AgentRun``, and ``InMemoryConversationStore``.

Requires:
    pip install httpx patitas[syntax]   # (or pip install chirp[all])
    ollama pull llama3.2

Run:
    ollama serve        # in one terminal
    python app.py       # in another

The index page names the command to run when Ollama is unreachable or has no
models. A macOS window uses the same app object; see prototypes/chirp_desktop.
"""

import contextvars
import os
import threading
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from chirp import App, AppConfig, EventStream, Fragment, Request, SSEEvent, Template
from chirp.ai import LLM, AgentRun, InMemoryConversationStore
from chirp.ai.errors import AIError, ProviderError
from chirp.ai.events import StreamEvent, StreamToolCallEvent, TokenEvent
from chirp.markdown import register_markdown_filter

TEMPLATES_DIR = Path(__file__).parent / "templates"

OLLAMA_BASE = os.environ.get("OLLAMA_BASE", "http://localhost:11434")
DEFAULT_MODEL = "llama3.2:3b"
_THREAD_ID = "default"

_model: str = DEFAULT_MODEL
_model_lock = threading.Lock()

config = AppConfig(
    template_dir=TEMPLATES_DIR,
    worker_mode="async",
    htmx=True,
)
app = App(config=config)
register_markdown_filter(app)

_store = InMemoryConversationStore()
_agent: AgentRun | None = None
_agent_model: str | None = None

SYSTEM_PROMPT = (
    "You are a helpful assistant with access to tools. "
    "You can manage notes (add, list, search), tell the current time, "
    "and evaluate math expressions. Use tools when they are relevant "
    "to the user's request. Be concise."
)


def _installed_entries(installed: list[Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for item in installed:
        if isinstance(item, str) and item:
            entries.append({"name": item})
        elif isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str) and name:
                entries.append(item)
    return entries


def _entry_size(entry: dict[str, Any]) -> int:
    """Ollama ``/api/tags`` reports on-disk size in bytes. Missing sizes sort last."""
    size = entry.get("size")
    if isinstance(size, int) and not isinstance(size, bool) and size >= 0:
        return size
    return 2**62


def _get_model(installed: list[Any] | None = None) -> str:
    """Return the selected model.

    When that model is not installed, pick the smallest one by ``/api/tags``
    ``size`` instead of whichever model the server listed first. A missing
    ``llama3.2:3b`` must not silently load an 18 GB model.
    """
    global _model, _agent, _agent_model
    with _model_lock:
        entries = _installed_entries(installed or [])
        names = {str(entry["name"]) for entry in entries}
        if entries and _model not in names:
            chosen = min(entries, key=lambda entry: (_entry_size(entry), str(entry["name"])))
            name = str(chosen["name"])
            if name != _model:
                _model = name
                # AgentRun captured the previous model name.
                _agent = None
                _agent_model = None
        return _model


def _timeout_message(model: str) -> str:
    return (
        f"Ollama timed out while loading {model}. "
        "A large model can take several minutes the first time it is used. "
        "Set OLLAMA_TIMEOUT to a larger number of seconds and send the message again."
    )


def _set_model(name: str) -> None:
    global _model, _agent, _agent_model
    with _model_lock:
        _model = name
    _agent = None
    _agent_model = None


async def _visible_history() -> list[dict[str, Any]]:
    """User/assistant turns for the chat transcript UI."""
    messages = await _store.load(_THREAD_ID)
    return [
        m
        for m in messages
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()
    ]


def _get_agent() -> AgentRun:
    """Return (and cache) an AgentRun wired to the current Ollama model.

    Chat requests use ``OLLAMA_TIMEOUT`` seconds (default 600) so a cold load
    can finish before httpx gives up.
    """
    global _agent, _agent_model
    app.freeze()
    model = _get_model()
    if _agent is None or _agent_model != model:
        llm = LLM(f"ollama:{model}")
        _agent = AgentRun(
            llm,
            app.tools,
            store=_store,
            system=SYSTEM_PROMPT,
            thread_id=_THREAD_ID,
        )
        _agent_model = model
    return _agent


async def _agent_events(
    *, append_user: bool = False, user_message: str = ""
) -> AsyncIterator[StreamEvent]:
    """Yield AgentRun stream events — patch point for tests."""
    agent = _get_agent()
    async for event in agent.stream(user_message, append_user=append_user):
        yield event


async def _collect_agent_reply(
    *, append_user: bool = False, user_message: str = ""
) -> tuple[str, list[str], bool]:
    """Run the agent loop and return (assistant_text, tool_names, failed)."""
    tools_called: list[str] = []
    parts: list[str] = []
    model = _get_model()
    try:
        async for event in _agent_events(append_user=append_user, user_message=user_message):
            if isinstance(event, StreamToolCallEvent):
                tools_called.append(event.name)
            elif isinstance(event, TokenEvent) and event.kind != "thinking":
                parts.append(event.text)
    except ProviderError as exc:
        return f"Ollama returned an error: {exc.status}", tools_called, True
    except httpx.TimeoutException:
        return _timeout_message(model), tools_called, True
    except httpx.ConnectError:
        return (
            "Could not connect to Ollama. Make sure it's running: `ollama serve`",
            tools_called,
            True,
        )
    except AIError as exc:
        return str(exc), tools_called, True
    except Exception as exc:
        return f"Error: {exc}", tools_called, True
    return "".join(parts) or "(no response)", tools_called, False


# ---------------------------------------------------------------------------
# Ollama HTTP client — model listing only (LLM calls use chirp.ai LLM)
# ---------------------------------------------------------------------------

_client_var: contextvars.ContextVar[httpx.AsyncClient | None] = contextvars.ContextVar(
    "ollama_client",
    default=None,
)


@app.on_worker_startup
async def worker_startup() -> None:
    _client_var.set(httpx.AsyncClient(base_url=OLLAMA_BASE, timeout=120.0))


@app.on_worker_shutdown
async def worker_shutdown() -> None:
    client = _client_var.get()
    if client:
        await client.aclose()
        _client_var.set(None)


def _get_client() -> httpx.AsyncClient:
    client = _client_var.get()
    if client is None:
        client = httpx.AsyncClient(base_url=OLLAMA_BASE, timeout=120.0)
        _client_var.set(client)
    return client


async def ollama_list_models(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """List installed models. Fail fast so a desktop window does not sit on a hung server."""
    response = await client.get("/api/tags", timeout=3.0)
    response.raise_for_status()
    models = response.json()["models"]
    if not isinstance(models, list):
        raise TypeError("Ollama /api/tags models was not a list.")
    return models


# ---------------------------------------------------------------------------
# In-memory note storage
# ---------------------------------------------------------------------------

_notes: list[dict[str, Any]] = []
_notes_lock = threading.Lock()
_next_id = 1


@app.tool("add_note", description="Add a note with an optional tag.")
def add_note(text: str, tag: str | None = None) -> dict:
    global _next_id
    with _notes_lock:
        note = {"id": _next_id, "text": text, "tag": tag}
        _next_id += 1
        _notes.append(note)
        return note


@app.tool("list_notes", description="List all saved notes.")
def list_notes() -> list[dict]:
    with _notes_lock:
        return list(_notes)


@app.tool("search_notes", description="Search notes by text substring.")
def search_notes(query: str) -> list[dict]:
    with _notes_lock:
        q = query.lower()
        return [n for n in _notes if q in n["text"].lower()]


@app.tool("get_current_time", description="Get the current date and time.")
def get_current_time() -> str:
    return datetime.now(UTC).strftime("%A, %B %d, %Y at %H:%M:%S UTC")


@app.tool(
    "calculate",
    description="Evaluate a math expression. Supports +, -, *, /, and parentheses.",
)
def calculate(expression: str) -> str:
    allowed = set("0123456789.+-*/() ")
    if not all(c in allowed for c in expression):
        return "Error: only numbers and +, -, *, / operators allowed"
    try:
        result = eval(expression, {"__builtins__": {}}, {})
    except Exception as exc:
        return f"Error: {exc}"
    return str(result)


@app.template_filter("format_args")
def format_args(args: dict) -> str:
    if not args:
        return "\u2014"
    parts = []
    for k, v in args.items():
        parts.append(f'{k}="{v}"' if isinstance(v, str) else f"{k}={v}")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
async def index():
    history = await _visible_history()
    models: list[str] = []
    raw_models: list[dict[str, Any]] = []
    setup_message = ""
    try:
        raw_models = await ollama_list_models(_get_client())
        models = [str(entry["name"]) for entry in raw_models if entry.get("name")]
        if not models:
            setup_message = f"Install a model with ollama pull {DEFAULT_MODEL}."
    except httpx.RequestError:
        setup_message = "Cannot reach Ollama. Open Ollama or start ollama serve."
    except httpx.HTTPStatusError as exc:
        setup_message = f"Ollama returned HTTP {exc.response.status_code}. Check the server."
    except ValueError, KeyError, TypeError:
        setup_message = f"Ollama returned an invalid model list. Check the server at {OLLAMA_BASE}."

    return Template(
        "chat.html",
        history=history,
        model=_get_model(raw_models),
        models=models,
        setup_message=setup_message,
    )


@app.route("/model", methods=["POST"], name="model.set")
async def set_model(request: Request):
    form = await request.form()
    name = (form.get("model") or "").strip()
    if name:
        _set_model(name)
    return Fragment("chat.html", "model_updated", model=name)


@app.route("/chat", methods=["POST"], name="chat.post", referenced=True)
async def post_chat(request: Request):
    form = await request.form()
    user_message = (form.get("message") or "").strip()

    if not user_message:
        return Fragment("chat.html", "empty_response")

    if form.get("stream") == "1":
        return EventStream(_stream_reply(user_message))

    await _store.append(_THREAD_ID, {"role": "user", "content": user_message})
    return Fragment(
        "chat.html",
        "chat_pending",
        user_content=user_message,
        model=_get_model(),
    )


@app.route("/chat/complete", name="chat.complete")
async def chat_complete():
    final_content, tools_called, failed = await _collect_agent_reply(append_user=False)
    return Fragment(
        "chat.html",
        "chat_response",
        assistant_content=final_content,
        tools_used=tools_called,
        failed=failed,
    )


async def _stream_reply(user_message: str) -> AsyncIterator[Fragment | SSEEvent]:
    model = _get_model()
    reply_id = f"reply-{uuid4().hex}"
    tools_id = f"{reply_id}-tools"
    cursor_id = f"{reply_id}-cursor"
    status_id = f"{reply_id}-status"
    thinking_id = f"{reply_id}-thinking"
    yield Fragment(
        "chat.html",
        "stream_start",
        user_content=user_message,
        model=model,
        reply_id=reply_id,
        tools_id=tools_id,
        cursor_id=cursor_id,
        status_id=status_id,
        thinking_id=thinking_id,
    )

    tools_called: list[str] = []
    tools_banner_sent = False
    thinking_started = False
    answer_started = False
    error = None
    try:
        async for event in _agent_events(append_user=True, user_message=user_message):
            if isinstance(event, StreamToolCallEvent):
                tools_called.append(event.name)
            elif isinstance(event, TokenEvent) and event.text:
                if event.kind == "thinking":
                    if not thinking_started:
                        thinking_started = True
                        yield Fragment(
                            "chat.html",
                            "stream_status",
                            target=status_id,
                            swap="outerHTML",
                            status_id=status_id,
                            status="Thinking…",
                        )
                    yield Fragment(
                        "chat.html",
                        "stream_thinking",
                        target=thinking_id,
                        swap="beforeend",
                        chunk=event.text,
                    )
                    continue
                if not answer_started:
                    answer_started = True
                    yield Fragment(
                        "chat.html",
                        "stream_status",
                        target=status_id,
                        swap="outerHTML",
                        status_id=status_id,
                        status="",
                    )
                if tools_called and not tools_banner_sent:
                    yield Fragment(
                        "chat.html",
                        "stream_tools_used",
                        target=tools_id,
                        swap="outerHTML",
                        tools_used=tools_called,
                    )
                    tools_banner_sent = True
                yield Fragment(
                    "chat.html", "stream_token", target=reply_id, swap="beforeend", chunk=event.text
                )
    except ProviderError as exc:
        error = f"Ollama returned an error: {exc.status}"
    except httpx.TimeoutException:
        error = _timeout_message(model)
    except httpx.ConnectError:
        error = "Could not connect to Ollama. Make sure it's running: `ollama serve`"
    except Exception as exc:
        error = f"Error: {exc}"

    if error:
        yield Fragment(
            "chat.html",
            "stream_error",
            target=status_id,
            swap="outerHTML",
            status_id=status_id,
            message=error,
        )
    yield SSEEvent(event="done", data=cursor_id)


@app.route("/feed", referenced=True)
def feed():
    async def generate():
        async for event in app.tool_events.subscribe():
            yield Fragment("chat.html", "activity_row", event=event)

    return EventStream(generate())


@app.route("/clear", methods=["POST"], name="chat.clear")
async def clear():
    global _agent
    await _store.clear(_THREAD_ID)
    _agent = None
    return Fragment("chat.html", "chat_cleared")


if __name__ == "__main__":
    app.run()
