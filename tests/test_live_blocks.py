"""Tests for the ``@app.live_block`` decorator and its contract checks."""

from dataclasses import replace
from pathlib import Path

import pytest

from chirp import App, AppConfig
from chirp.contracts import Severity, check_hypermedia_surface
from chirp.live_blocks import LiveBlockSpec
from chirp.templating.returns import Fragment, Template


@pytest.fixture
def tmpl_dir(tmp_path: Path) -> Path:
    d = tmp_path / "templates"
    d.mkdir()
    (d / "page.html").write_text(
        "<!doctype html><html><body>\n"
        "{% block header %}<h1>{{ slug }}</h1>{% end %}\n"
        "{% block body %}<p>body {{ slug }}</p>{% end %}\n"
        "{% block recent_updates %}<div>updates</div>{% end %}\n"
        "</body></html>\n"
    )
    return d


class TestLiveBlockDecorator:
    def test_decorator_registers_spec(self, tmpl_dir: Path) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.route("/docs/{slug}")
        def show(slug: str):
            return Template("page.html", slug=slug)

        @app.live_block("/docs/{slug}", "recent_updates")
        async def recent(slug: str):
            return Fragment("page.html", "recent_updates", slug=slug)

        spec = app._mutable_state.live_blocks[("/docs/{slug}", "recent_updates")]
        assert isinstance(spec, LiveBlockSpec)
        assert spec.route == "/docs/{slug}"
        assert spec.block == "recent_updates"
        assert spec.handler is recent
        assert spec.trigger == "load"
        assert spec.swap == "innerHTML"
        assert spec.skeleton is None
        assert spec.cache_seconds is None

    def test_decorator_forwards_options(self, tmpl_dir: Path) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.live_block(
            "/x",
            "header",
            trigger="load delay:100ms",
            swap="outerHTML",
            skeleton="<div class='skel'></div>",
            cache_seconds=60,
        )
        def h():
            return Fragment("page.html", "header")

        spec = app._mutable_state.live_blocks[("/x", "header")]
        assert spec.trigger == "load delay:100ms"
        assert spec.swap == "outerHTML"
        assert spec.skeleton == "<div class='skel'></div>"
        assert spec.cache_seconds == 60

    def test_returned_handler_is_the_original(self, tmpl_dir: Path) -> None:
        """Decorator must return the original function unchanged."""
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        def handler():
            return Fragment("page.html", "header")

        wrapped = app.live_block("/x", "header")(handler)
        assert wrapped is handler

    def test_decorator_raises_after_freeze(self, tmpl_dir: Path) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))
        app.freeze()
        with pytest.raises(RuntimeError):

            @app.live_block("/x", "header")
            def h():
                return Fragment("page.html", "header")


class TestLiveBlockChecks:
    def test_unreachable_route_flagged(self, tmpl_dir: Path) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.live_block("/nope", "header")
        def h():
            return Fragment("page.html", "header")

        result = check_hypermedia_surface(app)
        cats = {i.category for i in result.issues}
        assert "live_block_unreachable_route" in cats

    def test_imperative_route_validates_the_snapshotted_live_handlers(
        self, tmpl_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmpl_dir / "updates.html").write_text("{% block latest %}latest{% end %}")
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.route("/x")
        def show():
            return Template("page.html", slug="x")

        @app.live_block("/x", "latest")
        def good():
            return Fragment("updates.html", "latest")

        @app.live_block("/x", "header")
        def bad():
            return Fragment("updates.html", "header")

        snapshot = app._contract_check_snapshot()
        assert "/x" not in snapshot.route_templates
        # With the live registry empty, only the captured handlers can identify updates.html.
        app._mutable_state.live_blocks.clear()
        monkeypatch.setattr(App, "_contract_check_snapshot", lambda self: snapshot)
        result = check_hypermedia_surface(app)
        (issue,) = [issue for issue in result.issues if issue.category.startswith("live_block_")]
        assert (issue.category, issue.severity, issue.route, issue.template) == (
            "live_block_unknown",
            Severity.ERROR,
            "/x",
            "updates.html",
        )
        assert "declares block 'header'" in issue.message

    def test_valid_declaration_passes(self, tmpl_dir: Path) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.route("/x")
        def show():
            return Template("page.html", slug="x")

        @app.live_block("/x", "recent_updates")
        def live():
            return Fragment("page.html", "recent_updates")

        result = check_hypermedia_surface(app)
        for issue in result.issues:
            assert issue.category not in {
                "live_block_unknown",
                "live_block_unreachable_route",
            }

    def test_no_live_blocks_is_noop(self, tmpl_dir: Path) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.route("/x")
        def show():
            return Template("page.html", slug="x")

        result = check_hypermedia_surface(app)
        cats = {i.category for i in result.issues}
        assert "live_block_unknown" not in cats
        assert "live_block_unreachable_route" not in cats

    def test_empty_snapshot_ignores_app_live_blocks(
        self, tmpl_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.live_block("/missing", "header")
        def live():
            return Fragment("page.html", "header")

        snapshot = replace(app._contract_check_snapshot(), live_blocks=())
        monkeypatch.setattr(App, "_contract_check_snapshot", lambda self: snapshot)
        result = check_hypermedia_surface(app)
        assert not any(issue.category.startswith("live_block_") for issue in result.issues)
