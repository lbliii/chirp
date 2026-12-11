"""Offline managed htmx and Alpine files (#1103)."""

from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest

from chirp import App, AppConfig, Template
from chirp.app.managed_assets import (
    CATALOG,
    HTMX2_LAYOUT_CORE,
    HTMX2_LAYOUT_SSE,
    verify_managed_bundle,
)
from chirp.errors import ConfigurationError
from chirp.middleware.security_headers import SecurityHeadersConfig, content_security_policy
from chirp.middleware.stack import secure_stack
from chirp.server.alpine import alpine_snippet
from chirp.server.htmx import htmx_snippet
from chirp.testing import TestClient

_CDN_HOSTS = ("cdn.jsdelivr.net", "unpkg.com")
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _deny_outbound(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if page render opens a non-loopback socket."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create = socket.create_connection
    real_getaddrinfo = socket.getaddrinfo

    def host_of(address: object) -> str:
        if isinstance(address, tuple) and address:
            return str(address[0])
        if isinstance(address, str):
            return address
        return ""

    def connect(self: socket.socket, address: object) -> None:
        host = host_of(address)
        if host not in _LOOPBACK:
            raise OSError(f"outbound network blocked: {address!r}")
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: object) -> int:
        host = host_of(address)
        if host not in _LOOPBACK:
            raise OSError(f"outbound network blocked: {address!r}")
        return real_connect_ex(self, address)

    def create_connection(address: object, *args: object, **kwargs: object) -> socket.socket:
        if host_of(address) not in _LOOPBACK:
            raise OSError(f"outbound network blocked: {address!r}")
        return real_create(address, *args, **kwargs)

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        if host not in (None, "", *_LOOPBACK):
            raise OSError(f"outbound DNS blocked: {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


def _page(tmp_path: Path, **config: object) -> App:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "index.html").write_text(
        '{% extends "chirp/layouts/shell.html" %}{% block content %}<p>Offline</p>{% end %}',
        encoding="utf-8",
    )
    fields: dict[str, object] = {
        "template_dir": tmp_path,
        "static_dir": None,
        "htmx": True,
        "alpine": True,
        "csp_nonce_enabled": True,
        "managed_assets": "bundle",
    }
    fields.update(config)
    app = App(AppConfig(**fields))

    @app.route("/")
    def index() -> Template:
        return Template("index.html")

    return app


def test_cdn_default_keeps_todays_script_urls() -> None:
    assert AppConfig().managed_assets == "cdn"
    core = htmx_snippet("2.0.10")
    assert (
        '<script defer src="https://cdn.jsdelivr.net/npm/htmx.org@2.0.10/dist/htmx.min.js" '
        'data-chirp="htmx"'
    ) in core
    current = htmx_snippet("4.0.2")
    assert "https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js" in current
    assert "https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/ext/hx-sse.min.js" in current
    alpine = alpine_snippet("3.15.8")
    assert 'src="https://cdn.jsdelivr.net/npm/alpinejs@3.15.8/dist/cdn.min.js"' in alpine
    assert "https://cdn.jsdelivr.net/npm/@alpinejs/focus@3.15.8/dist/cdn.min.js" in alpine
    assert content_security_policy() == (
        "default-src 'self'; "
        "img-src 'self' data:; "
        "script-src 'self' https://unpkg.com https://cdn.jsdelivr.net; "
        "base-uri 'self'; frame-ancestors 'none'; object-src 'none'"
    )
    assert SecurityHeadersConfig().content_security_policy == content_security_policy()
    assert HTMX2_LAYOUT_CORE.startswith("https://cdn.jsdelivr.net/")
    assert HTMX2_LAYOUT_SSE.startswith("https://unpkg.com/")


def test_catalog_files_match_their_manifest_sha256() -> None:
    verify_managed_bundle()
    assert any(asset.relative.endswith("hx-sse.min.js") for asset in CATALOG)
    assert any(asset.relative == "htmx-ext-sse@2.2.2/sse.js" for asset in CATALOG)


def test_package_data_includes_the_bundle() -> None:
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"managed_assets/**/*.js"' in text
    assert '"managed_assets/PROVENANCE.md"' in text


@pytest.mark.issue(1103)
@pytest.mark.parametrize("htmx_version", ["2.0.10", "4.0.2", "4.0.0-beta5"])
async def test_bundle_renders_with_outbound_network_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, htmx_version: str
) -> None:
    _deny_outbound(monkeypatch)
    app = _page(tmp_path, htmx_version=htmx_version)
    async with TestClient(app) as client:
        page = await client.get("/")
        assert page.status == 200
        assert "<p>Offline</p>" in page.text
        lowered = page.text.lower()
        csp = page.header("content-security-policy") or ""
        for host in _CDN_HOSTS:
            assert host not in lowered
            assert host not in csp
        assert "script-src 'self'" in csp
        srcs = [src for src in page.text.split('src="')[1:] if src]
        urls = [item.split('"', 1)[0] for item in srcs]
        assert urls
        assert all(url.startswith("/_chirp/assets/") for url in urls)
        for name in ("mask", "intersect", "focus"):
            assert f"/_chirp/assets/@alpinejs/{name}@3.15.8/dist/cdn.min.js" in page.text
        assert "/_chirp/assets/alpinejs@3.15.8/dist/cdn.min.js" in page.text
        if htmx_version == "2.0.10":
            assert "/_chirp/assets/htmx.org@2.0.10/dist/htmx.min.js" in page.text
            assert "/_chirp/assets/htmx-ext-sse@2.2.2/sse.js" in page.text
        else:
            assert f"/_chirp/assets/htmx.org@{htmx_version}/dist/ext/hx-sse.min.js" in page.text
            assert "htmx-ext-sse@" not in page.text
        asset = await client.get(urls[0])
        assert asset.status == 200
        cache = asset.header("cache-control") or ""
        assert "max-age=31536000" in cache
        assert "immutable" in cache
        etag = asset.header("etag")
        assert etag
        cached = await client.get(urls[0], headers={"If-None-Match": etag})
        assert cached.status == 304


async def test_bundle_alpine_csp_build_is_local(tmp_path: Path) -> None:
    app = _page(tmp_path, alpine_csp=True, htmx_version="4.0.2")
    async with TestClient(app) as client:
        page = await client.get("/")
    assert "/_chirp/assets/@alpinejs/csp@3.15.8/dist/cdn.min.js" in page.text
    assert "alpinejs@3.15.8/dist/cdn.min.js" not in page.text
    csp = page.header("content-security-policy") or ""
    assert "cdn.jsdelivr.net" not in csp
    assert "unpkg.com" not in csp


def test_secure_stack_bundle_omits_script_cdns() -> None:
    bundled = secure_stack(AppConfig(managed_assets="bundle", secret_key="s"))
    headers = next(mw for mw in bundled if type(mw).__name__ == "SecurityHeadersMiddleware")
    policy = headers.config.content_security_policy
    assert "cdn.jsdelivr.net" not in policy
    assert "unpkg.com" not in policy
    assert "script-src 'self'" in policy
    default = secure_stack(AppConfig(secret_key="s"))
    default_headers = next(mw for mw in default if type(mw).__name__ == "SecurityHeadersMiddleware")
    default_policy = default_headers.config.content_security_policy
    assert "cdn.jsdelivr.net" in default_policy
    assert "unpkg.com" in default_policy


def test_bundle_rejects_a_second_url_owner_and_unknown_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ConfigurationError, match="htmx_asset_prefix"):
        AppConfig(managed_assets="bundle", htmx_asset_prefix="/vendor/htmx")
    with pytest.raises(ConfigurationError, match="managed_assets"):
        AppConfig(managed_assets="offline")
    monkeypatch.setenv("CHIRP_MANAGED_ASSETS", "bundle")
    assert AppConfig.from_env().managed_assets == "bundle"


def test_bundle_rejects_unshipped_pins(tmp_path: Path) -> None:
    alpine = _page(tmp_path, alpine_version="3.14.0")
    with pytest.raises(ConfigurationError, match=r"alpinejs@3\.14\.0/dist/cdn\.min\.js"):
        alpine.freeze()
    legacy = _page(tmp_path / "legacy", htmx_version="2.0.9", alpine=False)
    with pytest.raises(ConfigurationError, match=r"htmx\.org@2\.0\.9/dist/htmx\.min\.js"):
        legacy.freeze()
    unknown = _page(tmp_path / "unknown", htmx_version="4.1.0", alpine=False)
    with pytest.raises(ConfigurationError, match="Unsupported htmx 4 pin"):
        unknown.freeze()


@pytest.mark.issue(1103)
def test_tampered_bundle_file_fails_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from chirp.app import managed_assets

    dest = tmp_path / "bundle"
    shutil.copytree(managed_assets.bundle_directory(), dest)
    target = dest / "htmx.org@4.0.2" / "dist" / "htmx.min.js"
    data = bytearray(target.read_bytes())
    data[0] ^= 0xFF
    target.write_bytes(data)
    monkeypatch.setattr(managed_assets, "bundle_directory", lambda: dest)
    app = _page(tmp_path / "app", alpine=False)
    with pytest.raises(ConfigurationError, match=r"htmx\.org@4\.0\.2/dist/htmx\.min\.js"):
        app.freeze()
