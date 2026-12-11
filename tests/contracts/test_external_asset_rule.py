"""Desktop check profile flags author-written external script URLs."""

from __future__ import annotations

from pathlib import Path

import pytest

from chirp import App, AppConfig, Template
from chirp.cli._check import collect_check_result
from chirp.contracts.checker import check_hypermedia_surface
from chirp.contracts.types import Severity
from chirp.errors import ConfigurationError


def _app(tmp_path: Path, source: str) -> App:
    (tmp_path / "index.html").write_text(source, encoding="utf-8")
    app = App(AppConfig(template_dir=tmp_path, static_dir=None))

    @app.route("/")
    def index() -> Template:
        return Template("index.html")

    return app


def _external(app: App, profile: str | None = "desktop") -> list:
    return [
        issue
        for issue in check_hypermedia_surface(app, profile=profile).issues
        if issue.category == "external_asset_url"
    ]


def test_desktop_profile_flags_external_script_urls(tmp_path: Path) -> None:
    app = _app(
        tmp_path,
        "<html><body>"
        '<script src="https://cdn.jsdelivr.net/npm/htmx.org@2.0.10/dist/htmx.min.js"></script>'
        '<script src="//cdn.example/app.js"></script>'
        '<script src="/static/app.js"></script>'
        '<script src="{{ asset_url }}"></script>'
        "</body></html>",
    )
    issues = _external(app)
    urls = {issue.message for issue in issues}
    assert len(issues) == 2
    assert all(issue.severity is Severity.ERROR for issue in issues)
    assert any("cdn.jsdelivr.net" in message for message in urls)
    assert any("//cdn.example/app.js" in message for message in urls)
    assert _external(app, profile=None) == []


def test_desktop_profile_ignores_managed_layout_expressions(tmp_path: Path) -> None:
    app = _app(
        tmp_path,
        '{% extends "chirp/layouts/shell.html" %}{% block content %}<p>Hi</p>{% end %}',
    )
    assert _external(app) == []


def test_unknown_profile_names_the_only_choice(tmp_path: Path) -> None:
    app = _app(tmp_path, "<html></html>")
    with pytest.raises(ConfigurationError, match="desktop"):
        check_hypermedia_surface(app, profile="satellite")
    result = collect_check_result("unused:app", profile="satellite")
    assert result["ok"] is False
    assert result["error"]["code"] == "CHIRP_CHECK_PROFILE"


def test_app_check_accepts_the_desktop_profile(tmp_path: Path) -> None:
    app = _app(tmp_path, "<html><body><p>Hi</p></body></html>")
    app.check(profile="desktop")
