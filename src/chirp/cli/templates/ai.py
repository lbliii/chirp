"""AI scaffold templates (--ai)."""

AI_APP_PY = """\
\"\"\"AI chat scaffold with tool calls, streaming and plain HTML form submissions.\"\"\"

import os
from collections import deque
from functools import lru_cache
from threading import Lock
from uuid import uuid4

from project_paths import ROOT

from chirp import App, AppConfig, EventStream, Fragment, Request, Template, secure_stack
from chirp.ai import AgentRun, InMemoryConversationStore, LLM
from chirp.ai.events import StreamToolCallEvent, TokenEvent

app = App(
    AppConfig.from_env(
        htmx=True,
        csp_nonce_enabled=True,
        template_dir=ROOT / "templates",
        worker_mode="async",
        workers=1,
    )
)
for middleware in secure_stack(app.config):
    app.add_middleware(middleware)

_history_lock = Lock()
_llm = LLM(os.environ.get("CHIRP_LLM", "openai:gpt-4o-mini"))


@app.tool("get_time", description="Return the current UTC time")
def get_time() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


@app.tool("echo", description="Echo a message back")
def echo(message: str) -> str:
    return message


@lru_cache(maxsize=128)
def _history(thread_id: str) -> deque[tuple[str, str]]:
    # Keep only recent completed turns for this example's process-local history.
    return deque(maxlen=12)


def _messages(thread_id: str) -> list[dict[str, str]]:
    with _history_lock:
        return [
            {"role": role, "content": content}
            for prompt, answer in _history(thread_id)
            for role, content in (("user", prompt), ("assistant", answer))
        ]


async def _chat_events(thread_id: str, user_message: str):
    store = InMemoryConversationStore()
    for message in _messages(thread_id):
        await store.append(thread_id, message)
    app.freeze()
    agent = AgentRun(
        _llm, app.tools, store=store, thread_id=thread_id, system="You are a helpful assistant."
    )
    answer = []
    async for event in agent.stream(user_message):
        if isinstance(event, TokenEvent):
            answer.append(event.text)
        yield event
    with _history_lock:
        _history(thread_id).append((user_message, "".join(answer)))


def _thread(request: Request) -> str:
    return request.session.setdefault("chat_thread", uuid4().hex)


@app.route("/")
async def index(request: Request) -> Template:
    return Template("chat.html", messages=_messages(_thread(request)))


@app.route("/chat", methods=["POST"], name="chat.post")
async def post_chat(request: Request) -> Template | Fragment | EventStream:
    form = await request.form()
    user_message = (form.get("message") or "").strip()
    thread_id = _thread(request)
    # The managed htmx 4 SSE extension consumes the response to this POST.
    # An ordinary form submission waits for the same agent and renders a full page.
    streaming = request.htmx_request_type is not None and "text/event-stream" in request.headers.get(
        "accept", ""
    )
    if not user_message:
        error = "Enter a message."
        if streaming:
            return Fragment("chat.html", "chat_status", error=error)
        return Template("chat.html", messages=_messages(thread_id), error=error)

    if not streaming:
        async for _ in _chat_events(thread_id, user_message):
            pass
        return Template("chat.html", messages=_messages(thread_id))

    turn_id = uuid4().hex

    async def generate():
        yield Fragment("chat.html", "chat_status", target="chat-status")
        yield Fragment(
            "chat.html", "stream_start", target="messages", swap="beforeend",
            user_content=user_message, turn_id=turn_id,
        )
        async for event in _chat_events(thread_id, user_message):
            if isinstance(event, TokenEvent):
                yield Fragment(
                    "chat.html", "stream_token", target=f"assistant-{turn_id}",
                    swap="beforeend", text_chunk=event.text,
                )
            elif isinstance(event, StreamToolCallEvent):
                yield Fragment(
                    "chat.html", "activity_row", target=f"activity-{turn_id}",
                    swap="beforeend", tool_name=event.name,
                )

    return EventStream(generate())


if __name__ == "__main__":
    app.run()
"""

AI_CHAT_HTML = """\
{% extends "chirp/layouts/shell.html" %}
{% block title %}AI Chat{% end %}
{% block content %}
<h1>AI Chat</h1>
<div id="messages" aria-live="polite">
{% for msg in messages %}
{% if msg.content %}<p><strong>{{ msg.role }}:</strong> {{ msg.content }}</p>{% end %}
{% end %}
</div>
<div id="chat-status" aria-live="polite">
  {% block chat_status %}<span class="error">{{ error | default("") }}</span>{% end %}
</div>
<form action="/chat" method="post" hx-boost="false"
      {% if __chirp_htmx_tier__ == "4-preview" %}
      hx-post="/chat" hx-target="#chat-status" hx-swap="innerHTML"
      hx-sync="this:drop"
      {% end %}>
  {{ csrf_field() }}
  <div id="chat-input">
    <input name="message" aria-label="Message" placeholder="Ask anything..." autocomplete="off" required>
    <button type="submit">Send</button>
  </div>
</form>
{% end %}

{% block stream_start %}
<div class="chat-turn">
  <p><strong>user:</strong> {{ user_content }}</p>
  <p><strong>assistant:</strong> <span class="assistant-stream" id="assistant-{{ turn_id }}"></span></p>
  <div id="activity-{{ turn_id }}"></div>
</div>
{% end %}

{% block stream_token %}
<span>{{ text_chunk }}</span>
{% end %}

{% block activity_row %}
<p class="activity">Tool: {{ tool_name }}</p>
{% end %}

"""

AI_TEST_APP_PY = """\
\"\"\"Smoke tests for {name}.\"\"\"

from app import app
from chirp.testing import TestClient


async def test_index() -> None:
    async with TestClient(app) as client:
        response = await client.get("/")
        assert response.status == 200
        assert "AI Chat" in response.text
        assert 'action="/chat" method="post"' in response.text
        if app.config.htmx_version.startswith("4."):
            assert 'hx-post="/chat"' in response.text
"""

AI_ENV_EXAMPLE = """\
# LLM provider string (provider:model)
CHIRP_LLM=openai:gpt-4o-mini
OPENAI_API_KEY=sk-...
CHIRP_SECRET_KEY=change-me-in-production
"""
