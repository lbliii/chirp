"""End-to-end tests for route-scoped shell actions in mounted pages apps."""

import asyncio
import re
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from chirp import App, AppConfig
from chirp.app.diagnostics import probe_page
from chirp.app.template_globals import registered_template_global
from chirp.ext.chirp_ui import use_chirp_ui
from chirp.templating import navigation_swap
from chirp.testing import TestClient


def _create_shell_actions_app(tmp_path: Path) -> App:
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    (pages_dir / "forum").mkdir()
    (pages_dir / "forum" / "thread").mkdir()
    (pages_dir / "forum" / "archived").mkdir()

    (pages_dir / "_layout.html").write_text(
        '{% from "chirpui/shell_actions.html" import shell_actions_bar %}'
        '{% set shell_actions_target = shell_actions.target if shell_actions is defined and shell_actions else "chirp-shell-actions" %}'
        '<div class="chirpui-app-shell">'
        '<header class="chirpui-app-shell__topbar">'
        '<a href="/" class="chirpui-app-shell__brand">Forum</a>'
        '<div class="chirpui-app-shell__topbar-center"><span>Forum</span></div>'
        '<div class="chirpui-app-shell__topbar-end">'
        '<div id="{{ shell_actions_target }}" class="chirpui-app-shell__shell-actions">'
        "{% if shell_actions is defined %}{{ shell_actions_bar(shell_actions) }}{% end %}"
        "</div>"
        "</div>"
        "</header>"
        '<aside class="chirpui-app-shell__sidebar"><nav>Sidebar</nav></aside>'
        '<main id="main" class="chirpui-app-shell__main">'
        "{% block content %}{% end %}"
        "</main>"
        "</div>",
        encoding="utf-8",
    )

    (pages_dir / "forum" / "_context.py").write_text(
        """
from chirp import ShellAction, ShellActions, ShellActionZone


def context() -> dict:
    return {
        "shell_actions": ShellActions(
            primary=ShellActionZone(
                items=(ShellAction(id="new-thread", label="New thread", href="/forum/new"),)
            )
        )
    }
""",
        encoding="utf-8",
    )

    (pages_dir / "forum" / "page.py").write_text(
        """
from chirp import Page


def handler() -> Page:
    return Page("forum/page.html", "content", page_block_name="content")
""",
        encoding="utf-8",
    )
    (pages_dir / "forum" / "page.html").write_text(
        "{% block content %}<h1>Forum Index</h1><p>Root forum page.</p>{% end %}",
        encoding="utf-8",
    )

    (pages_dir / "forum" / "thread" / "_context.py").write_text(
        """
from chirp import ShellAction, ShellActions, ShellActionZone


def context() -> dict:
    return {
        "shell_actions": ShellActions(
            primary=ShellActionZone(
                items=(ShellAction(id="reply", label="Reply", href="/forum/thread/reply"),),
                remove=("new-thread",),
            )
        )
    }
""",
        encoding="utf-8",
    )
    (pages_dir / "forum" / "thread" / "page.py").write_text(
        """
from chirp import Page


def handler() -> Page:
    return Page("forum/thread/page.html", "content", page_block_name="content")
""",
        encoding="utf-8",
    )
    (pages_dir / "forum" / "thread" / "page.html").write_text(
        "{% block content %}<h1>Thread</h1><p>Thread detail page.</p>{% end %}",
        encoding="utf-8",
    )

    (pages_dir / "forum" / "archived" / "_context.py").write_text(
        """
from chirp import ShellActions, ShellActionZone


def context() -> dict:
    return {
        "shell_actions": ShellActions(
            primary=ShellActionZone(mode="replace"),
            controls=ShellActionZone(mode="replace"),
            overflow=ShellActionZone(mode="replace"),
        )
    }
""",
        encoding="utf-8",
    )
    (pages_dir / "forum" / "archived" / "page.py").write_text(
        """
from chirp import Page


def handler() -> Page:
    return Page("forum/archived/page.html", "content", page_block_name="content")
""",
        encoding="utf-8",
    )
    (pages_dir / "forum" / "archived" / "page.html").write_text(
        "{% block content %}<h1>Archived</h1><p>No shell actions here.</p>{% end %}",
        encoding="utf-8",
    )

    app = App(AppConfig(template_dir=str(pages_dir), debug=True, skip_contract_checks=True))
    use_chirp_ui(app)
    app.mount_pages(str(pages_dir))
    return app


class TestShellActionsMountedPages:
    async def test_boosted_navigation_updates_and_clears_shell_actions(
        self, tmp_path: Path
    ) -> None:
        app = _create_shell_actions_app(tmp_path)

        async with TestClient(app) as client:
            full_response = await client.get("/forum")
            assert full_response.status == 200
            assert 'id="chirp-shell-actions"' in full_response.text
            assert "New thread" in full_response.text

            thread_response = await client.fragment(
                "/forum/thread",
                target="main",
                headers={"HX-Boosted": "true"},
            )
            assert thread_response.status == 200
            assert "<h1>Thread</h1>" in thread_response.text
            assert 'id="chirp-shell-actions"' in thread_response.text
            assert 'hx-swap-oob="innerHTML"' in thread_response.text
            assert "Reply" in thread_response.text
            assert "New thread" not in thread_response.text

            archived_response = await client.fragment(
                "/forum/archived",
                target="main",
                headers={"HX-Boosted": "true"},
            )
            assert archived_response.status == 200
            assert "<h1>Archived</h1>" in archived_response.text
            assert (
                '<div id="chirp-shell-actions" hx-swap-oob="innerHTML">' in archived_response.text
            )
            assert "Reply" not in archived_response.text
            assert "New thread" not in archived_response.text

    @pytest.mark.parametrize("custom_swap_attrs", [False, True], ids=["default", "override"])
    async def test_route_link_attrs_reuses_compiled_navigation_resolver(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, custom_swap_attrs: bool
    ) -> None:
        make_swap_attrs = Mock(wraps=navigation_swap.make_swap_attrs)
        monkeypatch.setattr(navigation_swap, "make_swap_attrs", make_swap_attrs)
        app = _create_shell_actions_app(tmp_path)

        assert registered_template_global(app, "route_link_attrs")("/forum/thread") == {}
        assert make_swap_attrs.call_count == 0
        app.template_global("thread_href")(lambda: "/forum/thread")
        if custom_swap_attrs:
            app.template_global("swap_attrs")(lambda href: {"hx-target": "#custom"})

        (tmp_path / "pages" / "forum" / "page.html").write_text(
            "{% block content %}"
            '<a id="route-link" href="{{ thread_href() }}" '
            "{{ route_link_attrs(thread_href()) | html_attrs }}>Thread</a>"
            '<a id="swap-link" href="{{ thread_href() }}" '
            "{{ swap_attrs(thread_href()) | html_attrs }}>Thread</a>"
            "{% end %}",
            encoding="utf-8",
        )

        # A startup check can render pages after compilation but before freeze publishes them.
        expected_target = "#custom" if custom_swap_attrs else "#body"

        def check_links_during_freeze(app: App) -> None:
            probe = asyncio.run(probe_page(app, "/forum"))
            assert probe.status == 200
            assert re.search(r'<a id="route-link" href="/forum/thread"\s*>', probe.text)
            assert re.search(rf'<a id="swap-link"[^>]* hx-target="{expected_target}"', probe.text)

        app.bind_config(replace(app.config, skip_contract_checks=False))
        monkeypatch.setattr(App, "_run_debug_checks", check_links_during_freeze)
        await asyncio.to_thread(app.freeze)
        compiled_resolvers = make_swap_attrs.call_count
        async with TestClient(app) as client:
            response = await client.get("/forum")

        assert response.status == 200
        assert re.search(r'<a id="route-link"[^>]* hx-target="#body"', response.text)
        assert re.search(rf'<a id="swap-link"[^>]* hx-target="{expected_target}"', response.text)
        assert compiled_resolvers == 1
        assert make_swap_attrs.call_count == 1
