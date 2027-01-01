"""OOB region names are registered with Kida at freeze, never per request.

K-WARN-003 flags a child block the parent chain does not define. Chirp
renders those OOB blocks by name, so freeze registers every
``register_oob_region`` name (and the built-in ``shell_actions_oob``) with
``Environment.register_rendered_block`` when the installed Kida provides it.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

import pytest
from kida import ChoiceLoader, Environment, FileSystemLoader, PackageLoader

from chirp import App, AppConfig
from chirp.templating.integration import register_oob_rendered_blocks
from chirp.templating.returns import Fragment, Template
from chirp.testing import TestClient

_HAS_REGISTER_RENDERED_BLOCK = callable(getattr(Environment, "register_rendered_block", None))

_SHELL_LAYOUT = """\
{% extends "chirp/layouts/shell.html" %}
{% block content %}home{% end %}
{% block sidebar_oob %}<nav id="sidebar">side</nav>{% end %}
"""


class _FakeEnv:
    """Stand-in for a Kida Environment, with or without the new API."""

    def __init__(self, *, with_api: bool) -> None:
        self.registered: list[str] = []
        if with_api:
            self.register_rendered_block = self._register

    def _register(self, name: str) -> None:
        self.registered.append(name)


def _write_shell_app(tmp_path: Path) -> Path:
    (tmp_path / "_layout.html").write_text(_SHELL_LAYOUT, encoding="utf-8")
    (tmp_path / "page.html").write_text(
        '{% extends "_layout.html" %}{% block content %}page{% end %}',
        encoding="utf-8",
    )
    return tmp_path


def _strict_shell_env(template_dir: Path) -> Environment:
    return Environment(
        loader=ChoiceLoader(
            [
                FileSystemLoader(str(template_dir)),
                PackageLoader("chirp.templating", "macros"),
            ]
        ),
        autoescape=True,
        bytecode_cache=False,
        strict_warnings=True,
    )


def test_register_oob_rendered_blocks_records_each_name() -> None:
    env = _FakeEnv(with_api=True)
    register_oob_rendered_blocks(env, ("sidebar_oob", "shell_actions_oob"))  # type: ignore[arg-type]
    assert env.registered == ["sidebar_oob", "shell_actions_oob"]


def test_register_oob_rendered_blocks_skips_kida_without_api() -> None:
    env = _FakeEnv(with_api=False)
    register_oob_rendered_blocks(env, ("sidebar_oob",))  # type: ignore[arg-type]
    assert env.registered == []


def test_freeze_registers_oob_region_names_when_kida_supports_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registered: list[str] = []

    def _register(self: Environment, name: str) -> None:
        registered.append(name)

    monkeypatch.setattr(Environment, "register_rendered_block", _register, raising=False)

    app = App(AppConfig(template_dir=_write_shell_app(tmp_path), skip_contract_checks=True))
    app.register_oob_region("sidebar_oob", target_id="sidebar")

    @app.route("/")
    def index() -> Template:
        return Template("page.html")

    app.freeze()

    assert "sidebar_oob" in registered
    assert "shell_actions_oob" in registered


def test_freeze_succeeds_when_kida_lacks_register_rendered_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(Environment, "register_rendered_block", raising=False)

    app = App(AppConfig(template_dir=_write_shell_app(tmp_path), skip_contract_checks=True))
    app.register_oob_region("sidebar_oob", target_id="sidebar")

    @app.route("/")
    def index() -> Template:
        return Template("page.html")

    app.freeze()
    html = app.render(Fragment("_layout.html", "sidebar_oob"))
    assert "side" in html


async def test_request_does_not_register_rendered_blocks_or_clear_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_calls = 0
    cache_clears = 0
    original_register = getattr(Environment, "register_rendered_block", None)
    original_clear = Environment.clear_template_cache

    def _register(self: Environment, name: str) -> None:
        nonlocal register_calls
        register_calls += 1
        if callable(original_register):
            original_register(self, name)

    def _clear(self: Environment, *args: Any, **kwargs: Any) -> Any:
        nonlocal cache_clears
        cache_clears += 1
        return original_clear(self, *args, **kwargs)

    monkeypatch.setattr(Environment, "register_rendered_block", _register, raising=False)
    monkeypatch.setattr(Environment, "clear_template_cache", _clear)

    app = App(AppConfig(template_dir=_write_shell_app(tmp_path), skip_contract_checks=True))
    app.register_oob_region("sidebar_oob", target_id="sidebar")

    @app.route("/")
    def index() -> Template:
        return Template("page.html")

    app.freeze()
    registered_at_freeze = register_calls
    clears_at_freeze = cache_clears
    assert registered_at_freeze >= 1

    async with TestClient(app) as client:
        response = await client.get("/")

    assert response.status == 200
    assert register_calls == registered_at_freeze
    assert cache_clears == clears_at_freeze


@pytest.mark.skipif(
    not _HAS_REGISTER_RENDERED_BLOCK,
    reason="Kida register_rendered_block is unreleased",
)
def test_shell_layout_oob_block_skips_k_warn_003_under_strict_warnings(tmp_path: Path) -> None:
    template_dir = _write_shell_app(tmp_path)
    env = _strict_shell_env(template_dir)
    app = App(
        AppConfig(template_dir=template_dir, skip_contract_checks=True),
        kida_env=env,
    )
    app.register_oob_region("sidebar_oob", target_id="sidebar")

    @app.route("/")
    def index() -> Template:
        return Template("page.html")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        app.freeze()

    k_warn_003 = [
        item
        for item in caught
        if "K-WARN-003" in str(item.message) and "sidebar_oob" in str(item.message)
    ]
    assert k_warn_003 == []
    assert "sidebar_oob" in env.rendered_blocks
    html = app.render(Fragment("_layout.html", "sidebar_oob"))
    assert 'id="sidebar"' in html
    assert env.get_template("_layout.html").render_block("sidebar_oob", {}) == (
        '<nav id="sidebar">side</nav>'
    )
