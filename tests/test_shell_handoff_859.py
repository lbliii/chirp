"""Issue #859: UI-neutral shell actions + hypermedia handoff contract."""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from kida.exceptions import TemplateNotFoundError

from chirp import (
    AnnouncementHandoff,
    App,
    AppConfig,
    FocusHandoff,
    Fragment,
    HypermediaHandoff,
    Page,
    Response,
    ShellAction,
    ShellActions,
    ShellActionZone,
    TitleHandoff,
    apply_handoff,
)
from chirp.ext.chirp_ui import use_chirp_ui
from chirp.http.handoff import (
    ANNOUNCEMENTS_ELEMENT_ID,
    CHIRP_FOCUS_EVENT,
    announce_oob_html,
    title_oob_html,
)
from chirp.http.request import Request
from chirp.pages.shell_actions import ShellActionsRenderer, shell_actions_fragment
from chirp.server.negotiation import negotiate
from chirp.shell_actions import (
    SHELL_ACTIONS_CHIRPUI_TEMPLATE,
    SHELL_ACTIONS_TARGET,
    SHELL_ACTIONS_TEMPLATE,
)
from chirp.templating.integration import create_environment, render_fragment
from chirp.testing import TestClient

pytestmark = pytest.mark.issue(859)


def _boosted_request(path: str = "/page") -> Request:
    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request.from_asgi(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [
                (b"hx-request", b"true"),
                (b"hx-boosted", b"true"),
                (b"hx-target", b"main"),
            ],
            "query_string": b"",
            "http_version": "1.1",
            "server": ("127.0.0.1", 8000),
            "client": ("127.0.0.1", 1234),
        },
        receive=_receive,
    )


def _actions() -> ShellActions:
    return ShellActions(
        primary=ShellActionZone(
            items=(
                ShellAction(id="new", label="New item", href="/new"),
                ShellAction(
                    id="save",
                    label="Save",
                    kind="form",
                    form_action="/save",
                    hidden_fields=(("id", "1"),),
                    hx_post="/save",
                    hx_target="#toast",
                    hx_swap="innerHTML",
                ),
            )
        ),
        overflow=ShellActionZone(
            items=(ShellAction(id="archive", label="Archive", href="/archive"),)
        ),
    )


@pytest.fixture
def neutral_env(tmp_path: Path):
    """Kida env with Chirp macros only — no chirp-ui PackageLoader."""
    (tmp_path / "page.html").write_text(
        '<main id="main" tabindex="-1">'
        '{% block content %}<div id="page-content">Hello</div>{% end %}'
        "</main>",
        encoding="utf-8",
    )
    # create_environment ambient-loads chirp-ui when installed. For the
    # neutral contract we still use it (chirp-ui may be present), but the
    # default renderer must not *import* chirpui templates.
    return create_environment(AppConfig(template_dir=tmp_path), filters={}, globals_={}), tmp_path


class TestNeutralShellActionsRender:
    def test_default_renderer_is_chirp_template_not_chirpui(self) -> None:
        frag = shell_actions_fragment(_actions())
        assert frag is not None
        template, block, target = frag
        assert template == SHELL_ACTIONS_TEMPLATE
        assert "chirpui" not in template
        assert block == "content"
        assert target == SHELL_ACTIONS_TARGET

    def test_neutral_oob_html_has_no_chirpui_classes(self, neutral_env) -> None:
        env, _ = neutral_env
        html = render_fragment(
            env,
            Fragment(SHELL_ACTIONS_TEMPLATE, "content", shell_actions=_actions()),
        )
        assert "data-chirp-shell-actions" in html
        assert 'data-chirp-shell-zone="primary"' in html
        assert 'href="/new"' in html
        assert "New item" in html
        assert 'action="/save"' in html
        assert "chirpui-" not in html
        assert "chirpui/" not in html

    @pytest.mark.parametrize("htmx_tier", ["2-managed", "4-preview"])
    def test_shell_forms_select_disabling_attribute_and_keep_explicit_overrides(
        self, neutral_env, htmx_tier: str
    ) -> None:
        env, _ = neutral_env
        env.add_global("__chirp_htmx_tier__", htmx_tier)
        actions = _actions()
        default_attr, other_attr = (
            ("hx-disable", "hx-disabled-elt")
            if htmx_tier == "4-preview"
            else ("hx-disabled-elt", "hx-disable")
        )
        default_html = render_fragment(
            env, Fragment(SHELL_ACTIONS_TEMPLATE, "content", shell_actions=actions)
        )
        assert f'{default_attr}="find ' in default_html
        assert f'{other_attr}="' not in default_html
        assert 'hx-sync="this:drop"' in default_html
        assert 'hx-target="#toast"' in default_html
        overrides = ShellActions(
            primary=ShellActionZone(
                items=(
                    ShellAction(
                        id="reload",
                        label="Reload",
                        kind="form",
                        form_action="/reload",
                        hx_post="/reload",
                        hx_disinherit="hx-select hx-target hx-swap",
                        attrs=f'{default_attr}="this" hx-sync="this:queue" hx-target="#custom" '
                        'hx-swap="outerHTML" hx-select="#custom-fragment"',
                    ),
                ),
            ),
        )
        html = render_fragment(
            env, Fragment(SHELL_ACTIONS_TEMPLATE, "content", shell_actions=overrides)
        )
        assert html.count(f' {default_attr}="') == 1
        assert f'{default_attr}="this"' in html
        assert html.count(' hx-sync="') == 1
        assert 'hx-sync="this:queue"' in html
        assert html.count(' hx-target="') == 1
        assert 'hx-target="#custom"' in html
        assert html.count(' hx-swap="') == 1
        assert 'hx-swap="outerHTML"' in html
        assert html.count(' hx-select="') == 1
        assert 'hx-select="#custom-fragment"' in html

    def test_boosted_navigation_appends_neutral_shell_actions_oob(self, neutral_env) -> None:
        env, tmp_path = neutral_env
        (tmp_path / "page.html").write_text(
            '{% block content %}<div id="page-content">Body</div>{% end %}',
            encoding="utf-8",
        )
        result = negotiate(
            Page("page.html", "content", shell_actions=_actions()),
            kida_env=env,
            request=_boosted_request(),
        )
        assert 'id="chirp-shell-actions"' in result.text
        assert 'hx-swap-oob="innerHTML"' in result.text
        assert 'href="/new"' in result.text
        assert "chirpui-" not in result.text

    def test_boosted_navigation_clears_shell_actions_when_missing(self, neutral_env) -> None:
        env, tmp_path = neutral_env
        (tmp_path / "page.html").write_text(
            '{% block content %}<div id="page-content">Body</div>{% end %}',
            encoding="utf-8",
        )
        result = negotiate(
            Page("page.html", "content"),
            kida_env=env,
            request=_boosted_request(),
        )
        assert 'id="chirp-shell-actions"' in result.text
        assert 'hx-swap-oob="innerHTML"></div>' in result.text

    def test_explicit_renderer_override_without_replacing_transport(self, neutral_env) -> None:
        env, tmp_path = neutral_env
        custom = tmp_path / "chirp"
        custom.mkdir()
        (custom / "custom_actions.html").write_text(
            "{% fragment content %}"
            '<div data-app-renderer="1">{{ shell_actions.primary.items[0].label }}</div>'
            "{% end %}",
            encoding="utf-8",
        )
        renderer = ShellActionsRenderer(template="chirp/custom_actions.html", block="content")
        frag = shell_actions_fragment(_actions(), renderer)
        assert frag == ("chirp/custom_actions.html", "content", SHELL_ACTIONS_TARGET)
        html = render_fragment(
            env,
            Fragment(frag[0], frag[1], shell_actions=_actions()),
        )
        assert 'data-app-renderer="1"' in html
        assert "New item" in html

    def test_missing_custom_renderer_template_fails_loud(self, neutral_env) -> None:
        env, _ = neutral_env
        with pytest.raises(TemplateNotFoundError):
            render_fragment(
                env,
                Fragment("chirp/does-not-exist.html", "content", shell_actions=_actions()),
            )


class TestChirpUICompatibilityAdapter:
    def test_use_chirp_ui_registers_chirpui_renderer(self, tmp_path: Path) -> None:
        app = App(AppConfig(template_dir=tmp_path, debug=True, skip_contract_checks=True))
        use_chirp_ui(app)
        renderer = app._mutable_state.shell_actions_renderer
        assert isinstance(renderer, ShellActionsRenderer)
        assert renderer.template == SHELL_ACTIONS_CHIRPUI_TEMPLATE


class TestHypermediaHandoff:
    def test_title_and_announce_oob_markup(self) -> None:
        title = title_oob_html(TitleHandoff(title="Projects"))
        assert 'id="chirpui-document-title"' in title
        assert 'hx-swap-oob="true"' in title
        assert "Projects" in title

        announce = announce_oob_html(AnnouncementHandoff(message="Saved"))
        assert f'id="{ANNOUNCEMENTS_ELEMENT_ID}"' in announce
        assert 'aria-live="polite"' in announce
        assert 'hx-swap-oob="innerHTML"' in announce
        assert "Saved" in announce

    def test_apply_handoff_sets_focus_title_history_and_announcement(self) -> None:
        response = apply_handoff(
            Response(body='<div id="page-content">ok</div>'),
            HypermediaHandoff(
                focus=FocusHandoff(target="#page-heading", fallback="#main"),
                title=TitleHandoff(title="Dashboard", push_url="/dashboard"),
                announcement=AnnouncementHandoff(message="Loaded dashboard"),
            ),
        )
        assert response.header("HX-Push-Url") == "/dashboard"
        settle = response.header("HX-Trigger-After-Settle")
        assert settle is not None
        payload = json.loads(settle)
        assert CHIRP_FOCUS_EVENT in payload
        assert payload[CHIRP_FOCUS_EVENT]["target"] == "#page-heading"
        assert payload[CHIRP_FOCUS_EVENT]["fallback"] == "#main"
        assert 'id="chirpui-document-title"' in response.text
        assert "Dashboard" in response.text
        assert "Loaded dashboard" in response.text
        assert f'id="{ANNOUNCEMENTS_ELEMENT_ID}"' in response.text

    def test_title_oob_escapes_html(self) -> None:
        html = title_oob_html("<script>alert(1)</script>")
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    @pytest.mark.parametrize("managed_version", [None, "2.0.10"])
    async def test_managed_focus_handoff_preserves_dialect_and_public_headers(
        self, managed_version: str | None
    ) -> None:
        config = AppConfig(htmx=True, debug=True, skip_contract_checks=True)
        if managed_version is not None:
            config = AppConfig(
                htmx=True, htmx_version=managed_version, debug=True, skip_contract_checks=True
            )
        app = App(config)
        focus = HypermediaHandoff(focus=FocusHandoff(target='[data-profile="new"]'))
        prepared = apply_handoff(Response(b"<p>Profile</p>"), focus)

        @app.route("/")
        def focus_page():
            return prepared

        @app.route("/no-content")
        def no_content():
            return apply_handoff(Response(status=204), focus)

        @app.route("/custom-timing")
        def custom_timing():
            response = Response("<p>Profile</p>").with_hx_trigger_after_settle("otherEvent")
            return apply_handoff(response, focus)

        async with TestClient(app) as client:
            plain = await client.get("/")
            fragment = await client.fragment("/", request_type="partial")
            no_content_result = await client.fragment("/no-content", request_type="partial")
            custom = await client.fragment("/custom-timing", request_type="partial")

        assert plain.status == fragment.status == 200
        assert plain.text.startswith("<p>Profile</p>")
        assert "data-chirp-focus-target" not in plain.text
        assert plain.header("HX-Trigger-After-Settle")
        assert no_content_result.status == 204
        assert no_content_result.text == ""
        if managed_version is None:
            assert fragment.header("HX-Trigger-After-Settle") is None
            assert fragment.header("Vary") == "HX-Request, HX-Request-Type"
            assert 'data-chirp-focus-target="[data-profile=&quot;new&quot;]"' in fragment.text
            assert 'data-chirp-focus-fallback="#main"' in fragment.text
            assert no_content_result.header("HX-Trigger-After-Settle") is None
            assert custom.status == 500
            assert "HX-Trigger-After-Settle is unsupported" in custom.text
        else:
            assert fragment.header("HX-Trigger-After-Settle") == plain.header(
                "HX-Trigger-After-Settle"
            )
            assert fragment.text == "<p>Profile</p>"
            assert no_content_result.header("HX-Trigger-After-Settle")
            assert custom.status == 200
            payload = json.loads(custom.header("HX-Trigger-After-Settle") or "")
            assert "otherEvent" in payload
            assert CHIRP_FOCUS_EVENT in payload

    @pytest.mark.parametrize("cache_enabled", [False, True], ids=["uncached", "cached"])
    async def test_focus_handoff_conditional_requests_use_selected_bytes(
        self, cache_enabled: bool
    ) -> None:
        app = App(AppConfig(htmx=True, cache_middleware_enabled=cache_enabled))
        page = b"<p>Profile</p>"
        source_etag = '"profile-v1"'
        last_modified = "Wed, 02 Dec 2026 12:00:00 GMT"
        focus = HypermediaHandoff(focus=FocusHandoff(target="#profile"))
        calls = 0

        @app.route("/focus")
        def representation():
            nonlocal calls
            calls += 1
            response = Response(page).with_headers(
                {
                    "ETag": source_etag,
                    "Last-Modified": last_modified,
                    "Content-Length": str(len(page)),
                    "Vary": "Origin",
                }
            )
            return apply_handoff(response, focus)

        hx = {"HX-Request": "true", "HX-Request-Type": "partial"}
        async with (
            TestClient(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            plain = await client.get("/focus")
            selected = await client.get("/focus", headers={**hx, "If-None-Match": source_etag})
            etag = selected.headers["etag"]
            plain_304 = await client.get("/focus", headers={"If-None-Match": source_etag})
            selected_304 = await client.get("/focus", headers={**hx, "If-None-Match": etag})
            plain_with_selected_tag = await client.get("/focus", headers={"If-None-Match": etag})
            selected_with_plain_date = await client.get(
                "/focus", headers={**hx, "If-Modified-Since": last_modified}
            )

        assert plain.status_code == 200
        assert plain.content == page
        assert plain.headers.get_list("content-length") == [str(len(page))]
        assert plain.headers["etag"] == source_etag
        assert plain.headers["last-modified"] == last_modified
        assert plain_304.status_code == 304
        assert plain_with_selected_tag.status_code == 200
        assert selected.status_code == 200
        assert b'data-chirp-focus-target="#profile"' in selected.content
        assert selected.headers.get_list("content-length") == [str(len(selected.content))]
        assert selected.headers["vary"] == "HX-Request, HX-Request-Type, Origin"
        assert "last-modified" not in selected.headers
        assert etag != source_etag
        assert etag.startswith('"')
        assert selected_304.status_code == 304
        assert selected_304.content == b""
        assert selected_304.headers["etag"] == etag
        assert selected_304.headers["vary"] == selected.headers["vary"]
        assert selected_with_plain_date.status_code == 200
        assert selected_with_plain_date.headers["etag"] == etag
        assert calls == (2 if cache_enabled else 6)

    async def test_focus_handoff_before_content_encoding_middleware(self) -> None:
        app = App(AppConfig(htmx=True))
        focus = HypermediaHandoff(focus=FocusHandoff(target="#profile"))
        page = b"<p>Profile</p>"
        preencoded = gzip.compress(page, mtime=0)
        encoded_etag = '"encoded-original"'

        async def encode(request, next_handler):
            response = await next_handler(request)
            if request.path == "/already-encoded":
                return response
            return (
                replace(response, body=gzip.compress(response.body_bytes, mtime=0))
                .with_header("Content-Encoding", "gzip")
                .with_header("Content-Length", str(len(response.body_bytes)))
                .with_header("ETag", encoded_etag)
                .with_vary("Accept-Encoding")
            )

        app.add_middleware(encode)

        @app.route("/encoded-in-middleware")
        def encoded_in_middleware():
            return apply_handoff(Response(page), focus)

        @app.route("/already-encoded")
        def already_encoded():
            response = Response(preencoded).with_headers(
                {"Content-Encoding": "gzip", "ETag": encoded_etag}
            )
            return apply_handoff(response, focus)

        async with TestClient(app) as client:
            plain = await client.get("/encoded-in-middleware")
            encoded = await client.fragment("/encoded-in-middleware", request_type="partial")
            handler_encoded = await client.fragment("/already-encoded", request_type="partial")

        assert gzip.decompress(plain.body_bytes) == page
        assert plain.header("ETag") == encoded_etag
        assert encoded.status == 200
        assert encoded.header("Content-Encoding") == "gzip"
        assert b'data-chirp-focus-target="#profile"' in gzip.decompress(encoded.body_bytes)
        assert encoded.header("Vary") == "Accept-Encoding, HX-Request, HX-Request-Type"
        assert encoded.header("ETag") != encoded_etag
        assert handler_encoded.status == 200
        assert handler_encoded.body_bytes == preencoded
        assert handler_encoded.header("ETag") == encoded_etag
        assert handler_encoded.header("HX-Trigger-After-Settle") is None


class TestHandoffFullPlainAndHtmxPaths:
    async def test_full_page_and_htmx_fragment_with_shell_actions(self, tmp_path: Path) -> None:
        pages = tmp_path / "pages"
        pages.mkdir()
        (pages / "_layout.html").write_text(
            "<!DOCTYPE html><html><head>"
            '<title id="chirpui-document-title">{{ page_title ?? "App" }}</title>'
            '{% from "chirp/handoff.html" import live_region, handoff_runtime_script %}'
            '{% from "chirp/macros/shell_actions.html" import shell_actions_bar %}'
            "{{ handoff_runtime_script() }}"
            "</head><body>"
            "{{ live_region() }}"
            '<div id="chirp-shell-actions">'
            "{% if shell_actions is defined %}{{ shell_actions_bar(shell_actions) }}{% end %}"
            "</div>"
            '<main id="main" tabindex="-1" hx-boost="true" hx-target="#main" '
            'hx-swap="innerHTML" hx-select="#page-content">'
            '<div id="page-content">{% block content %}{% end %}</div>'
            "</main></body></html>",
            encoding="utf-8",
        )
        (pages / "_context.py").write_text(
            "from chirp import ShellAction, ShellActions, ShellActionZone\n"
            "def context():\n"
            "    return {\n"
            "        'page_title': 'Home',\n"
            "        'shell_actions': ShellActions(\n"
            "            primary=ShellActionZone(\n"
            "                items=(ShellAction(id='go', label='Go', href='/go'),)\n"
            "            )\n"
            "        ),\n"
            "    }\n",
            encoding="utf-8",
        )
        (pages / "page.py").write_text(
            "from chirp import Page\n"
            "def handler():\n"
            "    return Page('page.html', 'content', page_block_name='content')\n",
            encoding="utf-8",
        )
        (pages / "page.html").write_text(
            '{% block content %}<h1 id="page-heading">Home</h1>{% end %}',
            encoding="utf-8",
        )

        app = App(AppConfig(template_dir=str(pages), debug=True, skip_contract_checks=True))
        app.mount_pages(str(pages))

        async with TestClient(app) as client:
            full = await client.get("/")
            assert full.status == 200
            assert 'id="chirp-announcements"' in full.text
            assert 'data-chirp="handoff"' in full.text
            assert 'src="/_chirp/handoff.js"' in full.text
            assert "Go" in full.text
            assert "chirpui-shell-actions" not in full.text

            frag = await client.fragment(
                "/",
                headers={"HX-Boosted": "true", "HX-Target": "main"},
            )
            assert frag.status == 200
            assert 'id="chirp-shell-actions"' in frag.text
            assert 'hx-swap-oob="innerHTML"' in frag.text
            assert "Go" in frag.text
            assert "chirpui-" not in frag.text

            js = await client.get("/_chirp/handoff.js")
            assert js.status == 200
            assert b"chirp:focus" in js.body_bytes
            # CSP posture: external script, not an inline handler attribute.
            assert b"hx-on::" not in js.body_bytes


class TestMissingBlocksAndCspPosture:
    def test_handoff_runtime_is_external_script_marker(self, neutral_env) -> None:
        env, _ = neutral_env
        html = env.from_string(
            '{% from "chirp/handoff.html" import handoff_runtime_script %}'
            "{{ handoff_runtime_script() }}"
        ).render()
        assert 'src="/_chirp/handoff.js"' in html
        assert 'data-chirp="handoff"' in html
        assert "onclick=" not in html
        assert "hx-on::" not in html
