"""Desktop project scaffolding templates (``chirp new --desktop``).

``--desktop`` composes with ``--ai`` and ``--stream``. Placeholders
``__NAME__`` and ``__BUNDLE_ID__`` are filled by ``chirp.cli._new``.
"""

DESKTOP_ICONS_README = """\
# Icon

Add a 1024x1024 PNG at `icons/Icon.png`, then set this in `pyproject.toml`:

```toml
icon = "icons/Icon.png"
```

`chirp desktop build` accepts that file, or an `.icns`. Until the file is
there, leave `icon` unset. A placeholder image would fail the size check.
"""

DESKTOP_SMOKE_PY = """\
\"\"\"Window check for this desktop project.

``chirp desktop build --smoke smoke.py`` embeds it. Launch the ``.app`` with
``--smoke-test``. Pytest does not collect this file.
\"\"\"

from __future__ import annotations

import json
import sys
import time
from typing import Any


def verify(window: Any) -> dict[str, Any]:
    def wait_until(expression: str, timeout: float = 15) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if window.run_js(expression):
                return
            time.sleep(0.1)
        visible = window.run_js("document.body ? document.body.innerText.slice(-1200) : ''")
        raise RuntimeError(f"Timed out waiting for {expression}. Window text: {visible}")

    wait_until("!!window.htmx && !!window.htmx.version")
    origins = window.run_js(
        "JSON.stringify([...document.scripts]"
        ".filter(s => s.src && s.src.includes('htmx'))"
        ".map(s => new URL(s.src, location.href).origin === location.origin))"
    )
    flags = json.loads(origins)
    if not flags or not all(flags):
        raise RuntimeError(f"htmx scripts must load from this window: {origins}")
    wait_until("document.querySelector('#desktop-ready')?.innerText.includes('desktop-ready')")
    return {
        "frozen": bool(getattr(sys, "frozen", False)),
        "local_htmx": window.run_js("htmx.version"),
    }
"""

DESKTOP_AGENTS_APPENDIX = """\

## Desktop

This project opens in a native window with `chirp desktop run` (the same
command as `perch run`).

- Offline assets are on: `managed_assets="bundle"`. Do not add a CDN script URL.
- User files go through `user_data_dir` from `chirp.packaging`. On macOS that
  is `~/Library/Application Support/<bundle-id>`. Do not write inside this
  project directory or inside the `.app` bundle.
- Run `chirp check app:app --profile desktop` before shipping.
- `smoke.py` defines `verify(window)` for `chirp desktop build --smoke smoke.py`.
- Use an icon alone or text alone. Do not put a text label beside an icon.
  Leave text off a button unless the word is the action.
"""

DESKTOP_README_APPENDIX = """\

## Desktop window

`.python-version` pins the free-threaded interpreter (`3.14t`). uv reads that
selector from `.python-version`. `requires-python` stays `>=3.14,<3.15`
because the `t` suffix is not valid there. `[tool.uv] python-preference` asks
uv for a managed interpreter.

```sh
uv python install 3.14t
uv sync --locked
uv run chirp check app:app --profile desktop
uv run python -m pytest
uv run chirp desktop run
uv run chirp desktop build --dry-run
```

`chirp desktop build --dry-run` prints the macOS plan on any host. Building
the `.app` needs macOS. `chirp desktop run` and `perch run` open the window.

Notes and other user files use `chirp.packaging.user_data_dir` with the
bundle id in `[tool.perch]`. That directory is under the per-user data
path, not this project and not the bundle. Add a 1024x1024 PNG at
`icons/Icon.png` and set `icon` when you want a bundle icon.

`--desktop --ai` is a local streaming chat. Set `CHIRP_LLM` to call a
provider. `--desktop --stream` is the simulated token demo in the same window.
"""

DESKTOP_PYPROJECT_APPENDIX = """\

[tool.perch]
app = "app:app"
name = __DISPLAY__
bundle-id = __BUNDLE__
resources = ["templates", "icons"]
"""

_CONFIG_PREAMBLE = """\
BUNDLE_ID = "__BUNDLE_ID__"
_DEFAULT_SECRET = "change-me-before-deploying"
_secret = os.environ.get("CHIRP_SECRET_KEY", _DEFAULT_SECRET)
_env = os.environ.get("CHIRP_ENV", "development")
_debug = os.environ.get("CHIRP_DEBUG", "1" if _env != "production" else "0") not in (
    "0",
    "false",
    "False",
    "",
)
if _env != "development" and _secret == _DEFAULT_SECRET:
    raise RuntimeError(
        "Refusing to start in production with default secret key. "
        "Set CHIRP_SECRET_KEY to a strong random value."
    )
"""

DESKTOP_APP_PY = (
    '''\
"""__NAME__ — a Chirp app that opens in a native window."""

import os

from project_paths import ROOT

from chirp import App, AppConfig, Request, Template, secure_stack
from chirp.packaging import user_data_dir

'''
    + _CONFIG_PREAMBLE
    + """\
config = AppConfig.from_env(
    htmx=True,
    csp_nonce_enabled=True,
    secret_key=_secret,
    template_dir=ROOT / "templates",
    env=_env,
    debug=_debug,
    managed_assets="bundle",
)
app = App(config=config)
for middleware in secure_stack(config):
    app.add_middleware(middleware)


def _notes_path():
    return user_data_dir(BUNDLE_ID) / "notes.txt"


def _saved_notes() -> str:
    path = _notes_path()
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def _page(**extra: object) -> Template:
    return Template(
        "index.html",
        name="__NAME__",
        data_dir=str(user_data_dir(BUNDLE_ID)),
        notes=_saved_notes(),
        **extra,
    )


@app.route("/")
async def index(request: Request) -> Template:
    return _page()


@app.route("/note", methods=["POST"])
async def save_note(request: Request) -> Template:
    form = await request.form()
    text = (form.get("note") or "").strip()
    if text:
        directory = user_data_dir(BUNDLE_ID)
        directory.mkdir(parents=True, exist_ok=True)
        with _notes_path().open("a", encoding="utf-8") as handle:
            handle.write(text + "\\n")
    return _page()


if __name__ == "__main__":
    app.run()
"""
)

DESKTOP_INDEX_HTML = """\
{% extends "chirp/layouts/shell.html" %}
{% block title %}{{ name }}{% end %}
{% block content %}
<p id="desktop-ready">desktop-ready</p>
<h1>{{ name }}</h1>
<p>This window serves Chirp's offline assets.</p>
<p id="data-dir">{{ data_dir }}</p>
{% if notes %}<pre id="notes">{{ notes }}</pre>{% end %}
<form action="/note" method="post">
  {{ csrf_field() }}
  <input name="note" aria-label="Note" autocomplete="off" required>
  <button type="submit">Save</button>
</form>
{% end %}
"""

DESKTOP_TEST_APP_PY = '''\
"""Smoke tests for __NAME__."""

import re
from pathlib import Path

import pytest

from app import BUNDLE_ID, app
from chirp.packaging import user_data_dir
from chirp.testing import TestClient


def _csrf(page: str) -> str:
    match = re.search(r\'name="_csrf_token" value="([^"]+)"\', page)
    assert match is not None
    return match.group(1)


def _cookie(response) -> str:
    return next(value.split(";")[0] for name, value in response.headers if name == "set-cookie")


async def test_index_uses_offline_assets() -> None:
    async with TestClient(app) as client:
        response = await client.get("/")
    assert response.status == 200
    assert "desktop-ready" in response.text
    assert "cdn.jsdelivr.net" not in response.text
    assert "unpkg.com" not in response.text
    assert "/_chirp/assets/htmx.org@" in response.text
    assert app.config.managed_assets == "bundle"
    assert str(user_data_dir(BUNDLE_ID)) in response.text


async def test_note_is_stored_in_the_user_data_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    project = Path(__file__).resolve().parents[1]
    async with TestClient(app) as client:
        page = await client.get("/")
        response = await client.post(
            "/note",
            data={"note": "hello", "_csrf_token": _csrf(page.text)},
            headers={"Cookie": _cookie(page)},
        )
    assert response.status == 200
    directory = user_data_dir(BUNDLE_ID)
    assert (directory / "notes.txt").read_text(encoding="utf-8") == "hello\\n"
    assert "hello" in response.text
    assert not directory.resolve().is_relative_to(project.resolve())
'''

DESKTOP_AI_ENV_EXAMPLE = """\
# Optional. When unset, the chat streams a local reply and does not call a provider.
# CHIRP_LLM=openai:gpt-4o-mini
# OPENAI_API_KEY=sk-...
CHIRP_SECRET_KEY=change-me-in-production
"""

DESKTOP_AI_APP_PY = (
    '''\
"""__NAME__ — streaming chat in a desktop window."""

import os
from urllib.parse import quote

from project_paths import ROOT

from chirp import App, AppConfig, EventStream, Fragment, Request, Template, secure_stack
from chirp.ai.events import DoneEvent, StatusEvent, TokenEvent
from chirp.ai.streaming import stream_events_to_fragments
from chirp.packaging import user_data_dir

'''
    + _CONFIG_PREAMBLE
    + """\
app = App(
    AppConfig.from_env(
        htmx=True,
        csp_nonce_enabled=True,
        secret_key=_secret,
        template_dir=ROOT / "templates",
        env=_env,
        debug=_debug,
        managed_assets="bundle",
        worker_mode="async",
        sse_close_event="close",
    )
)
for middleware in secure_stack(app.config):
    app.add_middleware(middleware)


def _page(**extra: object) -> Template:
    context: dict[str, object] = {
        "data_dir": str(user_data_dir(BUNDLE_ID)),
        "answer": "",
        "error": "",
    }
    context.update(extra)
    return Template("chat.html", **context)


async def _demo_events(message: str):
    yield StatusEvent(phase="queued")
    yield StatusEvent(phase="loading", detail="local")
    yield StatusEvent(phase="streaming")
    for word in f"You asked: {message}".split(" "):
        yield TokenEvent(word + " ")
    yield DoneEvent(tokens_out=1)


async def _events(message: str):
    provider = os.environ.get("CHIRP_LLM", "").strip()
    if not provider:
        async for event in _demo_events(message):
            yield event
        return
    from chirp.ai import LLM

    async for event in LLM(provider).stream_events(message):
        yield event


@app.route("/")
async def index(request: Request) -> Template:
    return _page()


@app.route("/chat", methods=["POST"])
async def chat(request: Request) -> Template:
    form = await request.form()
    message = (form.get("message") or "").strip()
    if not message:
        return _page(error="Enter a message.")
    parts: list[str] = []
    async for event in _events(message):
        if isinstance(event, TokenEvent) and event.kind == "content":
            parts.append(event.text)
    return _page(answer="".join(parts))


@app.route("/chat/start", methods=["POST"])
async def start_chat(request: Request) -> Fragment:
    form = await request.form()
    message = (form.get("message") or "").strip()
    if not message:
        return Fragment("chat.html", "error", error="Enter a message.")
    return Fragment(
        "chat.html",
        "panel",
        stream_url="/chat/stream?message=" + quote(message),
    )


@app.route("/chat/stream", referenced=True)
async def chat_stream(request: Request) -> EventStream:
    message = (request.query.get("message") or "").strip() or "Hello"
    return EventStream(
        stream_events_to_fragments(
            _events(message),
            "chat.html",
            "answer",
            status_block="status",
        )
    )


if __name__ == "__main__":
    app.run()
"""
)

DESKTOP_AI_CHAT_HTML = """\
{% extends "chirp/layouts/shell.html" %}
{% block title %}Chat{% end %}
{% block content %}
<p id="desktop-ready">desktop-ready</p>
<h1>Chat</h1>
<p id="data-dir">{{ data_dir }}</p>
<div id="status"></div>
<div id="transcript" aria-live="polite">
{% if error %}<p>{{ error }}</p>{% end %}
{% if answer %}<p class="answer">{{ answer }}</p>{% end %}
</div>
<form action="/chat" method="post" hx-post="/chat/start" hx-target="#stream-slot" hx-swap="innerHTML">
  {{ csrf_field() }}
  <input name="message" aria-label="Message" autocomplete="off" required>
  <button type="submit">Send</button>
</form>
<div id="stream-slot"></div>
{% end %}

{% block error %}
<p>{{ error }}</p>
{% end %}

{% block panel %}
{% from "chirp/sse.html" import sse_scope %}
{% if (__chirp_htmx_tier__ | default("2-managed")) == "4-preview" %}
{{ sse_scope(stream_url, swap="answer", close="close", swap_style="innerHTML") }}
{% else %}
<div data-hx-ext="sse" data-sse-connect="{{ stream_url }}" data-sse-close="close" data-hx-disinherit="hx-target hx-swap">
  <div id="answer" data-sse-swap="answer" data-hx-target="this" data-hx-swap="innerHTML"></div>
  <div data-sse-swap="status" data-hx-target="this"></div>
</div>
{% end %}
{% end %}

{% block status %}
{% from "chirp/status.html" import stream_status %}
{{ stream_status(status) }}
{% end %}

{% block answer %}
<span class="answer">{{ text }}</span>
{% end %}
"""

DESKTOP_AI_TEST_APP_PY = '''\
"""Smoke tests for __NAME__."""

import os
import re

import pytest

from app import BUNDLE_ID, app
from chirp.packaging import user_data_dir
from chirp.testing import TestClient


def _csrf(page: str) -> str:
    match = re.search(r\'name="_csrf_token" value="([^"]+)"\', page)
    assert match is not None
    return match.group(1)


def _cookie(response) -> str:
    return next(value.split(";")[0] for name, value in response.headers if name == "set-cookie")


@pytest.fixture(autouse=True)
def _local_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHIRP_LLM", raising=False)


async def test_index_uses_offline_assets() -> None:
    async with TestClient(app) as client:
        response = await client.get("/")
    assert response.status == 200
    assert "desktop-ready" in response.text
    assert "Chat" in response.text
    assert "cdn.jsdelivr.net" not in response.text
    assert "/_chirp/assets/htmx.org@" in response.text
    assert app.config.managed_assets == "bundle"
    assert str(user_data_dir(BUNDLE_ID)) in response.text


async def test_plain_post_returns_the_local_answer() -> None:
    async with TestClient(app) as client:
        page = await client.get("/")
        response = await client.post(
            "/chat",
            data={"message": "Hello", "_csrf_token": _csrf(page.text)},
            headers={"Cookie": _cookie(page)},
        )
    assert response.status == 200
    assert "You asked: Hello" in response.text


async def test_stream_uses_loading_and_answer_fragments() -> None:
    async with TestClient(app) as client:
        page = await client.get("/")
        started = await client.post(
            "/chat/start",
            data={"message": "Hello", "_csrf_token": _csrf(page.text)},
            headers={"HX-Request": "true", "Cookie": _cookie(page)},
        )
        assert started.status == 200
        if app.config.htmx_version.startswith("4."):
            assert \'hx-sse:connect="/chat/stream?message=Hello"\' in started.text
            stream = await client.sse("/chat/stream?message=Hello", request_type="partial")
        else:
            assert \'data-sse-connect="/chat/stream?message=Hello"\' in started.text
            stream = await client.sse("/chat/stream?message=Hello")
    body = "".join(event.data for event in stream.events)
    assert "Queued" in body
    assert "Loading" in body
    assert "You asked: Hello" in body
    assert os.environ.get("CHIRP_LLM", "") == ""
'''

DESKTOP_STREAM_APP_PY = (
    '''\
"""__NAME__ — simulated token streaming in a desktop window."""

import asyncio
import os
from collections.abc import AsyncIterator
from urllib.parse import quote

from project_paths import ROOT

from chirp import (
    App,
    AppConfig,
    EventStream,
    Fragment,
    Request,
    Template,
    TemplateStream,
    secure_stack,
)
from chirp.packaging import user_data_dir

'''
    + _CONFIG_PREAMBLE
    + """\
TEMPLATES_DIR = ROOT / "templates"
app = App(
    AppConfig.from_env(
        htmx=True,
        csp_nonce_enabled=True,
        secret_key=_secret,
        template_dir=TEMPLATES_DIR,
        env=_env,
        debug=_debug,
        managed_assets="bundle",
        worker_mode="async",
        sse_close_event="close",
    )
)
for middleware in secure_stack(app.config):
    app.add_middleware(middleware)

TOKEN_DELAY = float(os.environ.get("STREAM_DELAY", "0.04"))


async def simulated_stream(prompt: str) -> AsyncIterator[str]:
    reply = (
        f"You asked: {prompt}\\n\\n"
        "Tokens stream to the browser — still just Python, no frontend build."
    )
    for word in reply.split(" "):
        await asyncio.sleep(TOKEN_DELAY)
        yield word + " "


@app.route("/")
async def index() -> Template:
    return Template(
        "index.html",
        title="__NAME__",
        data_dir=str(user_data_dir(BUNDLE_ID)),
    )


@app.route("/ask", methods=["POST"])
async def ask(request: Request) -> TemplateStream:
    form = await request.form()
    prompt = (form.get("prompt") or "").strip() or "Hello"
    return TemplateStream("response.html", prompt=prompt, stream=simulated_stream(prompt))


@app.route("/stream/start", methods=["POST"])
async def stream_start(request: Request) -> Fragment:
    form = await request.form()
    prompt = (form.get("prompt") or "").strip() or "Hello"
    stream_url = f"/stream?prompt={quote(prompt)}"
    return Fragment("sse_panel.html", "sse_panel", prompt=prompt, stream_url=stream_url)


@app.route("/stream", referenced=True)
async def stream(request: Request) -> EventStream:
    prompt = (request.query.get("prompt") or "").strip() or "Hello"

    async def generate():
        async for token in simulated_stream(prompt):
            yield Fragment(
                "sse_panel.html",
                "token",
                target="stream_token",
                swap="beforeend",
                text_chunk=token,
            )

    return EventStream(generate())


if __name__ == "__main__":
    app.run()
"""
)

DESKTOP_STREAM_INDEX_HTML = """\
{% extends "chirp/layouts/shell.html" %}
{% block title %}{{ title }} — streaming{% end %}
{% block head %}
  <style nonce="{{ csp_nonce() }}">
    body { font-family: system-ui, sans-serif; max-width: 40rem; margin: 2rem auto; padding: 0 1rem; }
    form { display: flex; gap: 0.5rem; margin: 0.5rem 0 1rem; }
    input { flex: 1; padding: 0.5rem; }
    .response { background: #f1f5f9; padding: 1rem; border-radius: 0.5rem; min-height: 4rem; white-space: pre-wrap; }
    .hint { color: #64748b; font-size: 0.875rem; }
    .prompt { color: #475569; margin-bottom: 0.5rem; }
  </style>
{% end %}
{% block content %}
  <p id="desktop-ready">desktop-ready</p>
  <h1>{{ title }}</h1>
  <p id="data-dir">{{ data_dir }}</p>
  <p class="hint">Simulated tokens — no API keys required.</p>

  <h2>TemplateStream</h2>
  <p class="hint">Plain form POST returns chunked HTML.</p>
  <form action="/ask" method="post">
    {{ csrf_field() }}
    <input name="prompt" aria-label="Prompt" placeholder="Hello" autocomplete="off">
    <button type="submit">Stream</button>
  </form>

  <h2>EventStream</h2>
  <p class="hint">htmx POST returns a panel, then parametric SSE.</p>
  <form action="/ask" method="post" hx-post="/stream/start"
        hx-target="#sse-section" hx-swap="innerHTML">
    {{ csrf_field() }}
    <input name="prompt" aria-label="Prompt" placeholder="Hello" autocomplete="off">
    <button type="submit">Stream SSE</button>
  </form>
  <div id="sse-section"><p class="hint">Submit to stream here.</p></div>
{% end %}
"""

DESKTOP_STREAM_TEST_EXTRA = """\


async def test_offline_assets_and_user_data_directory(app_module) -> None:
    from chirp.packaging import user_data_dir
    from chirp.testing import TestClient

    assert app_module.app.config.managed_assets == "bundle"
    async with TestClient(app_module.app) as client:
        response = await client.get("/")
    assert response.status == 200
    assert "desktop-ready" in response.text
    assert "cdn.jsdelivr.net" not in response.text
    assert "/_chirp/assets/" in response.text
    assert str(user_data_dir(app_module.BUNDLE_ID)) in response.text
"""
