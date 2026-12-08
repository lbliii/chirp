"""Managed htmx supports same-origin pins and desktop vendoring."""

from __future__ import annotations

import re
from hashlib import sha256

import pytest
from chirp_desktop.assets import prepare_assets

from chirp import App, AppConfig, Page
from chirp.app.htmx_manifest import compile_htmx_manifest
from chirp.testing import TestClient


async def test_managed_assets_on_web_and_desktop(tmp_path) -> None:
    (tmp_path / "index.html").write_text(
        "<html><body>{% block greeting %}<p>Hello</p>{% end %}"
        "{% if desktop_htmx is defined %}{{ desktop_htmx() | safe }}{% end %}</body></html>",
        encoding="utf-8",
    )
    config = AppConfig(template_dir=tmp_path, htmx=True, csp_nonce_enabled=True)
    expected = compile_htmx_manifest(enabled=True, version=config.htmx_version).assets
    for desktop in (False, True):
        app = App(config)

        @app.route("/")
        def index():
            return Page("index.html", "greeting")

        if desktop:
            prepare_assets(app)
        async with TestClient(app) as client:
            page = await client.get("/")
            assert page.status == 200
            tags = re.findall(r'<script[^>]+data-chirp="htmx(?:-extension)?"[^>]*>', page.text)
            assert len(tags) == len(expected)
            assert page.text.count('name="htmx-config"') == 1
            assert all(' nonce="' in tag for tag in tags)
            for tag, asset in zip(tags, expected, strict=True):
                url = re.search(r'src="([^"]+)"', tag)
                assert url is not None
                if desktop:
                    assert url.group(1).startswith("/_desktop/assets/htmx-4.0.2/dist/")
                    response = await client.get(url.group(1))
                    assert response.status == 200
                    assert sha256(response.body_bytes).hexdigest() == asset.sha256
                else:
                    assert url.group(1) == asset.url
            fragment = await client.fragment("/")
            assert fragment.text.strip() == "<p>Hello</p>"


@pytest.mark.parametrize("explicit_helper", [False, True])
async def test_desktop_managed_injection_needs_no_template_helper(
    tmp_path, explicit_helper: bool
) -> None:
    helper = "{% if desktop_htmx is defined %}{{ desktop_htmx() | safe }}{% end %}"
    (tmp_path / "index.html").write_text(
        "<html><body>{% block greeting %}<p>Hello</p>{% end %}"
        + (helper if explicit_helper else "")
        + "</body></html>",
        encoding="utf-8",
    )
    app = App(AppConfig(template_dir=tmp_path, htmx=True))

    @app.route("/")
    def index():
        return Page("index.html", "greeting")

    prepare_assets(app)
    expected = compile_htmx_manifest(enabled=True, version=app.config.htmx_version).assets
    async with TestClient(app) as client:
        page = await client.get("/")
        tags = re.findall(r'<script[^>]+data-chirp="htmx(?:-extension)?"[^>]*>', page.text)
        assert len(tags) == len(expected)
        for tag, asset in zip(tags, expected, strict=True):
            url = re.search(r'src="([^"]+)"', tag)
            assert url is not None
            assert url.group(1).startswith("/_desktop/assets/htmx-4.0.2/")
            response = await client.get(url.group(1))
            assert response.status == 200
            assert sha256(response.body_bytes).hexdigest() == asset.sha256


def test_other_managed_pin_names_the_version_to_fix() -> None:
    with pytest.raises(ValueError, match=r"bundles htmx 4\.0\.2.*requests '2\.0\.10'"):
        prepare_assets(App(AppConfig(htmx=True, htmx_version="2.0.10")))


def test_htmx_off_does_not_require_the_bundle(tmp_path) -> None:
    app = App(AppConfig(template_dir=tmp_path, htmx=False))
    prepare_assets(app)
