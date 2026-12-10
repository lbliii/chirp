"""Tests for chirp boost layout template.

Verifies the boost layout loads and renders with correct structure
for htmx-boost, SSE, and view transitions.
"""

import re
from pathlib import Path

import pytest
from kida import Environment, PackageLoader

from chirp import App, AppConfig, Template
from chirp.templating.filters import BUILTIN_FILTERS
from chirp.testing import TestClient


def _make_env() -> Environment:
    """Create a kida env that can load chirp layouts."""
    env = Environment(
        loader=PackageLoader("chirp.templating", "macros"),
        autoescape=True,
    )
    env.update_filters(BUILTIN_FILTERS)
    return env


class TestBoostLayout:
    def test_layout_loads_and_renders(self) -> None:
        env = _make_env()
        tpl = env.get_template("chirp/layouts/boost.html")
        html = tpl.render({"content": "Hello"}).strip()
        assert 'id="main"' in html
        assert 'hx-boost="true"' in html
        assert 'hx-target="#main"' in html
        assert 'hx-swap="innerHTML"' in html
        # Container must NOT have transition:true (only nav links do)
        assert 'hx-swap="innerHTML"' in html
        assert 'hx-select="#page-content"' in html
        # Newest navigation wins: older in-flight boosted requests are cancelled.
        assert 'hx-sync="#main:replace"' in html
        assert 'id="page-content"' in html
        main_swap = html[html.find('id="main"') : html.find('id="main"') + 120]
        assert "transition:true" not in main_swap
        assert 'meta name="view-transition"' in html
        assert "htmx.org" in html
        assert "htmx-ext-sse" in html
        assert ".sse-sink" in html

    def test_default_sse_scope_is_empty(self) -> None:
        """When sse_scope block is not overridden, no sse-connect appears."""
        env = _make_env()
        tpl = env.get_template("chirp/layouts/boost.html")
        html = tpl.render().strip()
        assert "sse-connect" not in html

    def test_sse_scope_block_renders_outside_main(self) -> None:
        """sse_scope block content appears after #main so connection persists."""
        env = _make_env()
        source = """
{% extends "chirp/layouts/boost.html" %}
{% block content %}
  <p>Hello</p>
{% endblock %}
{% block sse_scope %}
  {% from "chirp/sse.html" import sse_scope %}
  {{ sse_scope("/events") }}
{% endblock %}
"""
        tpl = env.from_string(source)
        html = tpl.render().strip()
        main_pos = html.find('id="main"')
        assert main_pos >= 0
        # First </div> after #main closes the main container (content has no nested divs)
        main_close = html.find("</div>", main_pos)
        assert main_close >= 0
        sse_pos = html.find("sse-connect=")
        assert sse_pos >= 0
        assert sse_pos > main_close, "sse_scope must render outside #main"


class TestShellLayout:
    """Tests for chirp shell layout (persistent app shell, no inherited hx-boost)."""

    def test_shell_layout_loads_and_renders(self) -> None:
        env = _make_env()
        tpl = env.get_template("chirp/layouts/shell.html")
        html = tpl.render({"content": "Hello"}).strip()
        assert 'id="main"' in html
        assert "hx-boost" not in html
        assert "hx-select" not in html
        assert 'id="page-content"' not in html
        assert "htmx.org" in html
        assert "htmx-ext-sse" in html

    def test_shell_layout_no_page_content_wrapper(self) -> None:
        """Shell layout renders content directly inside <main>, no wrapper div."""
        env = _make_env()
        tpl = env.get_template("chirp/layouts/shell.html")
        html = tpl.render({"content": "Fragment"}).strip()
        assert "page-content" not in html

    def test_shell_section_macro_renders(self) -> None:
        """shell_section macro produces hx-target/hx-swap for inner shells."""
        env = _make_env()
        source = """
{% from "chirp/macros/shell.html" import shell_section %}
{% call shell_section("forum-content") %}
  <p>Inner content</p>
{% end %}
"""
        tpl = env.from_string(source)
        html = tpl.render().strip()
        assert 'id="forum-content"' in html
        assert 'hx-target="#forum-content"' in html
        assert "Inner content" in html


@pytest.mark.parametrize("layout", ["boost", "shell"])
@pytest.mark.parametrize("version", ["4.0.2", "4.0.0-beta5", "2.0.10"])
async def test_framework_layout_loads_the_selected_runtime(
    tmp_path: Path, layout: str, version: str
) -> None:
    (tmp_path / "index.html").write_text(
        '{% extends "chirp/layouts/' + layout + '.html" %}'
        "{% block content %}<p>Page content</p>{% end %}",
        encoding="utf-8",
    )
    app = App(
        AppConfig(template_dir=tmp_path, htmx=True, htmx_version=version, csp_nonce_enabled=True)
    )

    @app.route("/")
    def index():
        return Template("index.html")

    async with TestClient(app) as client:
        response = await client.get("/")

    assert response.status == 200
    assert "<p>Page content</p>" in response.text
    assert response.text.count(f"htmx.org@{version}/dist/htmx.min.js") == 1
    if version.startswith("4."):
        config = response.text.index('<meta name="htmx-config"')
        core = response.text.index("htmx.min.js")
        compat = response.text.index("htmx-2-compat.min.js")
        sse = response.text.index("hx-sse.min.js")
        assert config < core < compat < sse
        csp = response.header("content-security-policy") or ""
        nonce = re.search(r"'nonce-([^']+)'", csp)
        assert nonce is not None
        managed_scripts = re.findall(
            r'<script[^>]+data-chirp-htmx-tier="4-preview"[^>]*>', response.text
        )
        assert len(managed_scripts) == 3
        assert all(f'nonce="{nonce.group(1)}"' in tag for tag in managed_scripts)
        assert response.text.count("htmx-2-compat.min.js") == 1
        assert response.text.count("hx-sse.min.js") == 1
        assert "htmx.org@2." not in response.text
        assert "htmx-ext-sse@" not in response.text
    else:
        assert "htmx-ext-sse@" in response.text
        assert "htmx.org@4." not in response.text
