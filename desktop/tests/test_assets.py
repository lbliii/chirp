"""The desktop host uses Chirp's public offline bundle."""

from __future__ import annotations

import re
from hashlib import sha256
from importlib.resources import files
from pathlib import Path

import pytest
from chirp_desktop.offline import enable_bundled_assets

from chirp import App, AppConfig, ConfigurationError, Page
from chirp.testing import TestClient


async def test_managed_assets_on_web_and_desktop(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text(
        "<html><body>{% block greeting %}<p>Hello</p>{% end %}</body></html>",
        encoding="utf-8",
    )
    config = AppConfig(template_dir=tmp_path, static_dir=None, htmx=True, csp_nonce_enabled=True)
    for desktop in (False, True):
        app = App(config)

        @app.route("/")
        def index():
            return Page("index.html", "greeting")

        if desktop:
            enable_bundled_assets(app)
            assert app.config.managed_assets == "bundle"
        async with TestClient(app) as client:
            page = await client.get("/")
            assert page.status == 200
            tags = re.findall(r'<script[^>]+data-chirp="htmx(?:-extension)?"[^>]*>', page.text)
            assert tags
            assert page.text.count('name="htmx-config"') == 1
            assert all(' nonce="' in tag for tag in tags)
            for tag in tags:
                url = re.search(r'src="([^"]+)"', tag)
                assert url is not None
                if desktop:
                    assert url.group(1).startswith("/_chirp/assets/")
                    response = await client.get(url.group(1))
                    assert response.status == 200
                    relative = url.group(1).removeprefix("/_chirp/assets/")
                    shipped = files("chirp").joinpath("managed_assets", relative).read_bytes()
                    assert sha256(response.body_bytes).digest() == sha256(shipped).digest()
                    assert "cdn.jsdelivr.net" not in page.text
                    assert "unpkg.com" not in page.text
                else:
                    assert url.group(1).startswith("https://")
            fragment = await client.fragment("/")
            assert fragment.text.strip() == "<p>Hello</p>"


@pytest.mark.parametrize("explicit_helper", [False, True])
async def test_desktop_managed_injection_needs_no_template_helper(
    tmp_path: Path, explicit_helper: bool
) -> None:
    helper = "{% if desktop_htmx is defined %}{{ desktop_htmx() | safe }}{% end %}"
    (tmp_path / "index.html").write_text(
        "<html><body>{% block greeting %}<p>Hello</p>{% end %}"
        + (helper if explicit_helper else "")
        + "</body></html>",
        encoding="utf-8",
    )
    app = App(AppConfig(template_dir=tmp_path, static_dir=None, htmx=True))

    @app.route("/")
    def index():
        return Page("index.html", "greeting")

    enable_bundled_assets(app)
    async with TestClient(app) as client:
        page = await client.get("/")
        tags = re.findall(r'<script[^>]+data-chirp="htmx(?:-extension)?"[^>]*>', page.text)
        assert tags
        for tag in tags:
            url = re.search(r'src="([^"]+)"', tag)
            assert url is not None
            assert url.group(1).startswith("/_chirp/assets/htmx.org@4.0.2/")
            response = await client.get(url.group(1))
            assert response.status == 200
            relative = url.group(1).removeprefix("/_chirp/assets/")
            shipped = files("chirp").joinpath("managed_assets", relative).read_bytes()
            assert response.body_bytes == shipped


def test_self_hosted_prefix_is_left_alone() -> None:
    app = App(AppConfig(htmx=True, htmx_asset_prefix="/vendor/htmx"))
    enable_bundled_assets(app)
    assert app.config.managed_assets == "cdn"
    assert app.config.htmx_asset_prefix == "/vendor/htmx"


def test_explicit_cdn_on_a_desktop_launch_uses_the_bundle() -> None:
    app = App(AppConfig(htmx=True, managed_assets="cdn"))
    enable_bundled_assets(app)
    assert app.config.managed_assets == "bundle"

    already = App(AppConfig(managed_assets="bundle"))
    enable_bundled_assets(already)
    assert already.config.managed_assets == "bundle"


def test_unshipped_pin_fails_when_the_desktop_app_freezes(tmp_path: Path) -> None:
    app = App(AppConfig(template_dir=tmp_path, static_dir=None, htmx=True, htmx_version="2.0.9"))

    @app.route("/")
    def index() -> str:
        return "ok"

    enable_bundled_assets(app)
    with pytest.raises(ConfigurationError, match=r"htmx\.org@2\.0\.9/dist/htmx\.min\.js"):
        app.freeze()


def test_htmx_off_still_enables_the_bundle(tmp_path: Path) -> None:
    app = App(AppConfig(template_dir=tmp_path, static_dir=None, htmx=False))

    @app.route("/")
    def index() -> str:
        return "ok"

    enable_bundled_assets(app)
    assert app.config.managed_assets == "bundle"
    app.freeze()
