"""Contract checks for chirp-ui Alpine runtime wiring (#191)."""

from __future__ import annotations

from pathlib import Path

import pytest

chirp_ui = pytest.importorskip("chirp_ui")

from chirp import App, AppConfig, Template  # noqa: E402
from chirp.contracts import check_hypermedia_surface  # noqa: E402
from chirp.contracts.types import Severity  # noqa: E402
from chirp.ext.chirp_ui import use_chirp_ui  # noqa: E402

_PAGE = (
    "<!DOCTYPE html><html><head></head><body>"
    '{% from "chirpui/theme_toggle.html" import theme_toggle %}'
    "{{ theme_toggle() }}"
    "</body></html>"
)
_STATIC_PAGE = (
    "<!DOCTYPE html><html><head></head><body>"
    '{% from "chirpui/card.html" import card %}'
    "{{ card(title='Static') }}"
    "</body></html>"
)


class TestChirpUIAlpineRuntimeContract:
    def test_wired_app_passes_probe(self, tmp_path: Path) -> None:
        (tmp_path / "page.html").write_text(_PAGE)
        app = App(AppConfig(template_dir=str(tmp_path), debug=True))
        use_chirp_ui(app)

        @app.route("/")
        def index():
            return Template("page.html")

        result = check_hypermedia_surface(app)
        runtime_issues = [i for i in result.issues if i.category == "chirpui_alpine_runtime"]
        assert runtime_issues == []

    def test_missing_runtime_script_is_error_in_debug(self, tmp_path: Path) -> None:
        (tmp_path / "page.html").write_text(_PAGE)
        app = App(
            AppConfig(
                template_dir=str(tmp_path),
                debug=True,
                alpine=False,
                skip_contract_checks=True,
            )
        )
        # Explicit-loading contract (#860): register the chirp-ui template loader
        # and filters WITHOUT use_chirp_ui(app) (which would force alpine=True and
        # inject the runtime). This is the documented "equivalent explicit
        # App.add_loader + filter integration" path — the app renders chirp-ui
        # interactive macros but never wires chirpui-alpine.js, which is exactly
        # the mismatch this rule must catch.
        from kida import PackageLoader

        app.add_loader(PackageLoader("chirp_ui", "templates"))
        chirp_ui.register_filters(app)
        app.set_contract_check_data("chirpui_components", frozenset(["card.html"]))

        @app.route("/")
        def index():
            return Template("page.html")

        result = check_hypermedia_surface(app)
        runtime_issues = [i for i in result.issues if i.category == "chirpui_alpine_runtime"]
        assert len(runtime_issues) == 1
        assert runtime_issues[0].severity == Severity.ERROR
        assert "chirpui-alpine.js" in (runtime_issues[0].details or "")

    def test_no_interactive_pages_skips_probe(self, tmp_path: Path) -> None:
        (tmp_path / "page.html").write_text(_STATIC_PAGE)
        app = App(AppConfig(template_dir=str(tmp_path), debug=True))
        use_chirp_ui(app)

        @app.route("/")
        def index():
            return Template("page.html")

        result = check_hypermedia_surface(app)
        runtime_issues = [i for i in result.issues if i.category == "chirpui_alpine_runtime"]
        assert runtime_issues == []


@pytest.mark.parametrize(
    ("page", "prefix"),
    [(_PAGE, "/sample"), (_STATIC_PAGE, "/sample"), (_PAGE, "/検索")],
    ids=["interactive", "noninteractive", "unicode-path"],
)
def test_configured_probe_stays_on_one_route_at_freeze_and_check(
    tmp_path: Path, page: str, prefix: str
) -> None:
    (tmp_path / "page.html").write_text(page)
    app = App(AppConfig(template_dir=str(tmp_path), debug=True))
    selected_path = f"{prefix}/1"
    use_chirp_ui(app, alpine_probe_path=selected_path)
    calls: list[str] = []

    @app.route("/")
    def unrelated():
        calls.append("unrelated")
        raise RuntimeError("Lazy data is unavailable")

    @app.route(f"{prefix}/{{number:int}}")
    def sample(number: int):
        calls.append(f"{prefix}/{number}")
        return Template("page.html")

    app.freeze()
    assert calls == [selected_path]
    app.check()
    assert calls == [selected_path, selected_path]


def test_configured_probe_still_checks_served_html(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The existing marker suppresses injection, but the tag has no runtime.
    page = _PAGE.replace("</head>", '<script data-chirp="chirpui-alpine"></script></head>')
    (tmp_path / "page.html").write_text(page)
    app = App(AppConfig(template_dir=str(tmp_path), debug=True))
    use_chirp_ui(app, alpine_probe_path="/sample")

    @app.route("/sample")
    def sample():
        return Template("page.html")

    with pytest.raises(SystemExit) as exc:
        app.freeze()
    assert exc.value.code == 1
    report = capsys.readouterr().err
    assert "/sample" in report
    assert "missing registration script" in report


@pytest.mark.parametrize(
    "path",
    [
        "",
        "sample",
        "https://example.org/sample",
        "//example.org/sample",
        "/\\example.org",
        "/sample?x=1",
        "/sample#anchor",
        "/sample/{id:int}",
        "/sample/<id>",
        "/sample\n",
    ],
)
def test_invalid_configured_probe_path_is_rejected(path: str) -> None:
    with pytest.raises(ValueError, match="alpine_probe_path must be a concrete local GET path"):
        use_chirp_ui(App(), alpine_probe_path=path)


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("/missing", "no GET route matches"),
        ("/post-only", "does not accept GET"),
        ("/failing", "HTTP 500"),
        ("/data", "did not return text/html"),
    ],
)
def test_unusable_configured_probe_is_reported_without_fallback(path: str, reason: str) -> None:
    app = App()
    use_chirp_ui(app, alpine_probe_path=path)
    unrelated_calls: list[str] = []

    @app.route("/")
    def unrelated():
        unrelated_calls.append("unrelated")
        return "unexpected probe"

    @app.route("/post-only", methods=["POST"])
    def post_only():
        return "post"

    @app.route("/failing")
    def failing():
        raise RuntimeError("Probe failed")

    @app.route("/data")
    def data():
        return {"status": "ok"}

    app.freeze()
    result = check_hypermedia_surface(app)
    runtime_issues = [i for i in result.issues if i.category == "chirpui_alpine_runtime"]
    assert len(runtime_issues) == 1
    assert runtime_issues[0].severity == Severity.WARNING
    assert runtime_issues[0].route == path
    assert reason in runtime_issues[0].message
    assert not unrelated_calls
