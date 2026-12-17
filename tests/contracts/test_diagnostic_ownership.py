"""Diagnostic ownership is decided by origin, never by template name."""

from __future__ import annotations

from pathlib import Path

import pytest

from chirp import App
from chirp.config import AppConfig
from chirp.contracts import Owner, check_hypermedia_surface
from chirp.contracts.ownership import owner_of_origin


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _framework_app(tmp_path: Path) -> tuple[App, Path, Path]:
    """An app whose component dirs include a framework tree outside the app root."""
    app_root = tmp_path / "site"
    framework = tmp_path / "framework_pkg" / "_templates"
    _write(app_root / "templates" / "index.html", "<html><body><h1>Home</h1></body></html>")
    _write(app_root / "templates" / "views" / "unused_user.html", "<p>mine</p>")
    # Same logical names a name-prefix check would treat as the user's.
    _write(framework / "views" / "unused_framework.html", "<p>framework</p>")
    _write(framework / "themes" / "unused_theme.html", "<p>framework theme</p>")
    app = App(
        AppConfig(
            template_dir=app_root / "templates",
            component_dirs=(framework,),
            owned_roots=(app_root,),
        )
    )

    @app.route("/")
    def index():
        from chirp.templating.returns import Template

        return Template("index.html")

    app.freeze()
    return app, app_root, framework


@pytest.mark.issue(1183)
def test_every_returned_issue_has_an_owner(tmp_path: Path) -> None:
    app, _, _ = _framework_app(tmp_path)
    result = check_hypermedia_surface(app)
    assert result.issues
    assert all(isinstance(issue.owner, Owner) for issue in result.issues)


def test_dead_templates_are_owned_by_where_they_live(tmp_path: Path) -> None:
    app, _, _ = _framework_app(tmp_path)
    dead = {
        issue.template: issue.owner
        for issue in check_hypermedia_surface(app).issues
        if issue.category == "dead"
    }
    assert dead["views/unused_user.html"] is Owner.APP
    assert dead["views/unused_framework.html"] is Owner.FRAMEWORK
    # "themes/" used to be skipped by name; now it is reported with its owner.
    assert dead["themes/unused_theme.html"] is Owner.FRAMEWORK


def test_chirp_templates_are_owned_by_chirp(tmp_path: Path) -> None:
    app, _, _ = _framework_app(tmp_path)
    env = app._runtime_state.kida_env
    assert env is not None
    _, filename = env.loader.get_source("chirp/forms.html")
    assert owner_of_origin(filename, (tmp_path / "site",)) is Owner.CHIRP


def test_user_facing_view_keeps_app_issues_and_every_error(tmp_path: Path) -> None:
    app, _, _ = _framework_app(tmp_path)
    result = check_hypermedia_surface(app)
    visible = result.for_app()
    assert all(
        issue.owner is Owner.APP or issue.severity.value == "error" for issue in visible.issues
    )
    assert any(issue.owner is Owner.FRAMEWORK for issue in result.issues)
    assert not any(
        issue.owner is Owner.FRAMEWORK and issue.severity.value != "error"
        for issue in visible.issues
    )


def test_name_prefixes_do_not_decide_ownership() -> None:
    """Guard: the dead-template check must not go back to name-prefix heuristics."""
    source = (Path(__file__).parents[2] / "src/chirp/contracts/checker.py").read_text()
    dead_check = source[source.index("dead = sorted(") :]
    dead_check = dead_check[: dead_check.index("result.dead_templates_found += 1")]
    assert 'startswith(("chirp/", "themes/"))' not in dead_check
    assert "ownership.template_owner" in dead_check
