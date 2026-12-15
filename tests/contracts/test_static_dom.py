"""Tests for static DOM integrity contract rules (#238)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from chirp import App, AppConfig, EventStream, Fragment
from chirp.contracts import Severity, check_hypermedia_surface
from chirp.contracts.rules_static_dom import (
    check_duplicate_static_ids,
    check_oob_fragment_producers,
    infer_fragment_producers,
    infer_handler_fragment_blocks,
)
from chirp.contracts.rules_swap import check_swap_safety
from chirp.realtime.signals import SignalSpec
from chirp.routing.router import Route, Router


def _render_primary_fragment(value):
    app, calls = value
    calls.append("primary")
    return app.render(Fragment("live.html", "primary_oob"))


def _primary_signal_render(value):
    return _render_primary_fragment(value)


def _render_derived_fragment(app):
    return app.render(Fragment("live.html", "derived_oob"))


def _stream_from_module_helper(value):
    def generate():
        yield _render_primary_fragment(value)

    return generate()


class TestSelectInheritanceGuidance:
    @pytest.mark.issue(235)
    def test_recommends_hx_select_override_not_disinherit(self):
        template_sources = {
            "_layouts/base.html": (
                '<main hx-boost="true" hx-select="#page-content">'
                "{% block content %}{% endblock %}"
                "</main>"
            ),
            "pages/edit.html": (
                '{% extends "../_layouts/base.html" %}'
                "{% block content %}"
                '<form hx-post="/save"><button>Save</button></form>'
                "{% endblock %}"
            ),
        }

        issues = check_swap_safety(template_sources)

        assert len(issues) == 1
        assert issues[0].category == "select_inheritance"
        assert "explicit selector matching" in issues[0].message
        assert "hx-disinherit" not in issues[0].message


class TestDuplicateStaticIds:
    @pytest.mark.issue(238)
    def test_warns_on_repeated_static_id(self):
        issues = check_duplicate_static_ids(
            {
                "page.html": ('<div id="panel">one</div><section id="panel">two</section>'),
            }
        )

        assert len(issues) == 1
        assert issues[0].category == "duplicate_id"
        assert issues[0].severity == Severity.WARNING
        assert 'id="panel"' in issues[0].message

    def test_skips_framework_templates(self):
        issues = check_duplicate_static_ids(
            {"chirp/components/shell.html": '<div id="x"></div><div id="x"></div>'}
        )
        assert issues == []


class TestOobFragmentProducers:
    def test_renderer_uses_its_bound_helper_even_when_a_module_helper_has_the_same_name(self):
        def _render_primary_fragment(value):
            return Fragment("live.html", "local_oob", value=value)

        def from_closure(value):
            return _render_primary_fragment(value)

        def from_parameter(_render_primary_fragment, value):
            return _render_primary_fragment(value)

        assert infer_handler_fragment_blocks(from_closure) == {"local_oob"}
        assert infer_handler_fragment_blocks(from_parameter) == set()

    def test_nested_generator_resolves_helper_in_its_own_scope(self):
        def with_parameter(value):
            def generate(_render_primary_fragment):
                yield _render_primary_fragment(value)

            return generate(str)

        assert infer_handler_fragment_blocks(_stream_from_module_helper) == {"primary_oob"}
        assert infer_handler_fragment_blocks(with_parameter) == set()

    @pytest.mark.issue(238)
    def test_warns_when_oob_fragment_has_no_producer(self):
        template_sources = {
            "layout.html": (
                "{% fragment ticker_strip_sse %}"
                '<div id="ticker" hx-swap-oob="innerHTML">waiting</div>'
                "{% endfragment %}"
            ),
        }

        def dead_stream():
            async def generate():
                if False:
                    yield Fragment("layout.html", "other_block")

            return EventStream(generate())

        router = Router()
        router.add(Route("/events", dead_stream, methods=frozenset({"GET"})))

        issues = check_oob_fragment_producers(template_sources, router)

        assert len(issues) == 1
        assert issues[0].category == "oob_fragment_orphan"
        assert "ticker_strip_sse" in issues[0].message

    def test_no_warning_when_route_yields_fragment(self):
        template_sources = {
            "layout.html": (
                "{% fragment ticker_strip_sse %}"
                '<div id="ticker" hx-swap-oob="innerHTML">live</div>'
                "{% endfragment %}"
            ),
        }

        def stream():
            async def generate():
                yield Fragment("layout.html", "ticker_strip_sse")

            return EventStream(generate())

        router = Router()
        router.add(Route("/events", stream, methods=frozenset({"GET"})))

        issues = check_oob_fragment_producers(template_sources, router)

        assert issues == []

    def test_infer_fragment_producers_finds_yield_in_nested_generator(self):
        def stream():
            async def generate():
                yield Fragment("layout.html", "ticker_strip_sse")

            return EventStream(generate())

        produced, blocks = infer_fragment_producers(stream)
        assert produced == {("layout.html", "ticker_strip_sse")}
        assert blocks == {"ticker_strip_sse"}


class TestStaticDomIntegration:
    def test_oob_producers_use_captured_snapshot(self, tmp_path):
        (tmp_path / "live.html").write_text(
            '{% fragment primary_oob %}<div hx-swap-oob="true">primary</div>{% endfragment %}'
        )
        app = App(config=AppConfig(template_dir=tmp_path, debug=False))

        @app.signal("existing")
        async def existing():
            if False:
                yield None

        app.freeze()
        snapshot = app._contract_check_snapshot()
        registry = app._mutable_state.signal_registry
        assert registry is not None
        registry.register(SignalSpec(name="late", render=_primary_signal_render))

        with patch.object(App, "_contract_check_snapshot", return_value=snapshot):
            result = check_hypermedia_surface(app)

        orphans = [issue for issue in result.issues if issue.category == "oob_fragment_orphan"]
        assert len(orphans) == 1
        assert orphans[0].severity == Severity.WARNING
        assert orphans[0].template == "live.html"
        assert "primary_oob" in orphans[0].message

    def test_signal_render_callbacks_are_oob_producers(self, tmp_path):
        (tmp_path / "live.html").write_text(
            '{% fragment primary_oob %}<div hx-swap-oob="true">primary</div>{% endfragment %}'
            '{% fragment derived_oob %}<div hx-swap-oob="true">derived</div>{% endfragment %}'
            '{% fragment unused_oob %}<div hx-swap-oob="true">unused</div>{% endfragment %}'
        )
        app = App(config=AppConfig(template_dir=tmp_path, debug=False))
        calls = []

        @app.route("/")
        def index():
            return "ok"

        @app.signal("primary", render=_primary_signal_render)
        async def primary():
            if False:
                yield None

        def render_derived(value):
            calls.append("derived")
            return _render_derived_fragment(app)

        @app.derived("derived", on=("primary",), render=render_derived)
        def derived(value):
            return value

        app.freeze()
        result = check_hypermedia_surface(app)

        assert calls == []
        assert 'hx-swap-oob="true">primary' in _primary_signal_render((app, calls))
        assert 'hx-swap-oob="true">derived' in render_derived(None)
        orphans = [issue for issue in result.issues if issue.category == "oob_fragment_orphan"]
        assert len(orphans) == 1
        assert orphans[0].severity == Severity.WARNING
        assert orphans[0].template == "live.html"
        assert "unused_oob" in orphans[0].message

    def test_app_check_surfaces_duplicate_id(self, tmp_path):
        tmpl = tmp_path / "templates"
        tmpl.mkdir()
        (tmpl / "page.html").write_text(
            '<!doctype html><html><body><div id="dup"></div><span id="dup"></span></body></html>'
        )
        app = App(config=AppConfig(template_dir=str(tmpl), debug=False))

        @app.route("/")
        def index():
            from chirp import Template

            return Template("page.html")

        app.freeze()
        result = check_hypermedia_surface(app)
        dup_issues = [i for i in result.issues if i.category == "duplicate_id"]
        assert dup_issues
