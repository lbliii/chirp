"""Rendered htmx provisioning for every generated project profile."""

from pathlib import Path

import pytest

from tests.cli.conftest import run_and_parse, scaffold

_RENDER_INDEX = """
import asyncio
import json
from html.parser import HTMLParser

from app import app
from chirp.testing import TestClient


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.htmx = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            src = dict(attrs).get("src", "")
            if "htmx.org@" in src or "htmx-ext-sse@" in src:
                self.htmx.append(src)


async def render():
    async with TestClient(app) as client:
        response = await client.get("/")
    scripts = Scripts()
    scripts.feed(response.text)
    print(json.dumps({"status": response.status, "htmx": scripts.htmx}))


asyncio.run(render())
"""

_MANAGED_SCRIPTS = [
    f"https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/{path}"
    for path in ("htmx.min.js", "ext/htmx-2-compat.min.js", "ext/hx-sse.min.js")
]
_BUNDLE_SCRIPTS = [
    f"/_chirp/assets/htmx.org@4.0.2/dist/{path}"
    for path in ("htmx.min.js", "ext/htmx-2-compat.min.js", "ext/hx-sse.min.js")
]


@pytest.mark.parametrize(
    "profile",
    [
        "minimal",
        "skill",
        "v2",
        "v2_chirpui",
        "shell",
        "shell_chirpui",
        "sse",
        "stream",
        "ai",
        "desktop",
        "desktop_ai",
        "desktop_stream",
    ],
)
def test_generated_page_provisions_one_ordered_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    if profile.endswith("_chirpui"):
        pytest.importorskip("chirp_ui")
    if profile == "skill":
        pytest.importorskip("cryptography")
    if profile == "ai":
        pytest.importorskip("httpx")
    project = scaffold(tmp_path, monkeypatch, mode=profile)
    result = run_and_parse(project, _RENDER_INDEX, extra_env={"CHIRP_DEBUG": "0"})
    assert result.returncode == 0, result.stdout + result.stderr
    if profile in {"minimal", "skill"}:
        expected = []
    elif profile.startswith("desktop"):
        expected = _BUNDLE_SCRIPTS
    else:
        expected = _MANAGED_SCRIPTS
    assert result.payload == {"status": 200, "htmx": expected}, result.stderr
