"""Freeze-time provisioning proof for the explicit htmx 4 preview (#545)."""

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError

import pytest

from chirp import App, AppConfig
from chirp.app.htmx_manifest import (
    HTMX4_GA_VERSION,
    HTMX4_PREVIEW_VERSION,
    HTMX_ROLLBACK_VERSION,
    compile_htmx_manifest,
)
from chirp.errors import ConfigurationError
from chirp.server.htmx import htmx_manifest_snippet
from chirp.testing import TestClient

pytestmark = pytest.mark.issue(545)


def test_manifest_preserves_disabled_and_historical_non4_behavior() -> None:
    disabled = compile_htmx_manifest(enabled=False, version=HTMX4_PREVIEW_VERSION)
    assert disabled.tier == "disabled"
    assert disabled.assets == ()

    managed = compile_htmx_manifest(enabled=True, version="2.1.0")
    assert managed.tier == "2-managed"
    assert [asset.role for asset in managed.assets] == ["core"]
    assert managed.assets[0].url.endswith("htmx.org@2.1.0/dist/htmx.min.js")
    assert managed.rollback_version == HTMX_ROLLBACK_VERSION


def test_managed_default_and_explicit_rollback_select_matching_bundles() -> None:
    defaults = AppConfig(htmx=True)
    manifest = compile_htmx_manifest(enabled=defaults.htmx, version=defaults.htmx_version)
    assert manifest.version == HTMX4_GA_VERSION
    assert [asset.role for asset in manifest.assets] == ["core", "compat", "sse"]

    rollback = compile_htmx_manifest(enabled=True, version=HTMX_ROLLBACK_VERSION)
    assert rollback.tier == "2-managed"
    assert [asset.role for asset in rollback.assets] == ["core"]


def test_manifest_local_prefix_preserves_order_and_integrity() -> None:
    cdn = compile_htmx_manifest(enabled=True, version=HTMX4_GA_VERSION)
    local = compile_htmx_manifest(
        enabled=True, version=HTMX4_GA_VERSION, asset_prefix="/vendor/htmx"
    )
    assert [asset.role for asset in local.assets] == [asset.role for asset in cdn.assets]
    assert [asset.sha256 for asset in local.assets] == [asset.sha256 for asset in cdn.assets]
    assert [asset.url for asset in local.assets] == [
        "/vendor/htmx/" + asset.url.split(f"/htmx.org@{HTMX4_GA_VERSION}/", 1)[1]
        for asset in cdn.assets
    ]


@pytest.mark.parametrize(
    ("version", "digests"),
    [
        (
            HTMX4_PREVIEW_VERSION,
            [
                "192d2d425dda6834bd15973a10f55940cea217a3a840f3f819ffd16063be9a68",
                "7d7fe881d6ae6d4e661b0113e8504bb15acfc1dc1970f07db109bb20c432e53d",
                "fcc844a52779d8450c1c4796feea8d038943f908b9ee974322c276230e6c86cc",
            ],
        ),
        (
            HTMX4_GA_VERSION,
            [
                "fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd",
                "e98eff067af00002b0cd8b37c73e42f8d6a7266df3d3aa4c2874234430db2bf6",
                "650d88a96a017a50ca0e16ffcf8663ca9ebd12a7e2e73ab22086540e5924ce5f",
            ],
        ),
    ],
)
def test_preview_manifest_is_exact_ordered_and_immutable(version: str, digests: list[str]) -> None:
    manifest = compile_htmx_manifest(enabled=True, version=version)

    assert manifest.tier == "4-preview"
    assert [asset.role for asset in manifest.assets] == ["core", "compat", "sse"]
    assert [asset.url.rsplit("/", 1)[-1] for asset in manifest.assets] == [
        "htmx.min.js",
        "htmx-2-compat.min.js",
        "hx-sse.min.js",
    ]
    assert all(f"htmx.org@{version}/dist/" in asset.url for asset in manifest.assets)
    assert [asset.sha256 for asset in manifest.assets] == digests
    assert manifest.client_policy is not None
    assert manifest.client_policy.no_swap_statuses == (204, 304, "5xx")
    assert manifest.client_policy.default_timeout_ms == 60_000
    assert manifest.client_policy.inheritance == "implicit-compat"
    assert manifest.client_policy.history == "refetch"
    assert manifest.client_policy.oob_order == "main-first"
    assert manifest.client_policy.delete_form_data == "explicit"
    assert manifest.client_policy.queue == "hx-sync"
    assert manifest.client_policy.compat_swap_error_responses is True
    with pytest.raises(FrozenInstanceError):
        # Deliberately violate the frozen contract to prove runtime enforcement.
        manifest.version = "4.0.0"  # type: ignore[misc]


@pytest.mark.parametrize("version", ["4", "4.0.0", "4.0.0-beta6", "4.0.3", "v4.0.2", "^4.0.2"])
def test_unknown_or_malformed_htmx4_pin_fails_before_serving(version: str) -> None:
    app = App(AppConfig(htmx=True, htmx_version=version))

    @app.route("/")
    def index():
        return "<html><body>never served</body></html>"

    with pytest.raises(ConfigurationError, match="supported exact pin"):
        app.freeze()


def test_preview_snippet_carries_order_metadata_and_shared_nonce() -> None:
    manifest = compile_htmx_manifest(enabled=True, version=HTMX4_PREVIEW_VERSION)
    snippet = htmx_manifest_snippet(manifest, nonce="PREVIEW-NONCE")

    # core, compat, sse, plus the inline navigation sync guard
    assert snippet.count("<script") == 4
    assert snippet.count('<meta name="htmx-config"') == 1
    config_match = re.search(r'<meta name="htmx-config" content="([^"]+)"', snippet)
    assert config_match is not None
    assert json.loads(html.unescape(config_match.group(1))) == {
        "noSwap": [204, 304, "5xx"],
        "defaultTimeout": 60_000,
        "compat": {"swapErrorResponseCodes": True},
    }
    assert snippet.index("htmx-config") < snippet.index("htmx.min.js")
    assert snippet.count('nonce="PREVIEW-NONCE"') == 4
    assert snippet.count('data-chirp-htmx-tier="4-preview"') == 4
    assert snippet.count(f'data-chirp-htmx-version="{HTMX4_PREVIEW_VERSION}"') == 4
    assert snippet.index("htmx.min.js") < snippet.index("htmx-2-compat.min.js")
    assert snippet.index("htmx-2-compat.min.js") < snippet.index("hx-sse.min.js")


@pytest.mark.parametrize("version", [HTMX4_PREVIEW_VERSION, HTMX4_GA_VERSION])
async def test_freeze_publishes_manifest_used_by_buffered_injection(version: str) -> None:
    app = App(AppConfig(htmx=True, htmx_version=version))

    @app.route("/")
    def index():
        return "<html><body>preview</body></html>"

    async with TestClient(app) as client:
        response = await client.get("/")

    manifest = app._runtime_state.htmx_manifest
    assert manifest is not None
    assert manifest.tier == "4-preview"
    assert manifest.version == version
    assert response.text.count(f'data-chirp-htmx-version="{version}"') == 4
    assert [response.text.index(asset.url) for asset in manifest.assets] == sorted(
        response.text.index(asset.url) for asset in manifest.assets
    )


async def test_preview_whole_bundle_dedups_on_manual_core_marker() -> None:
    app = App(AppConfig(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION))

    @app.route("/")
    def index():
        return '<html><body><script data-chirp="htmx" src="/self/core.js"></script></body></html>'

    async with TestClient(app) as client:
        response = await client.get("/")

    assert response.text.count('data-chirp="htmx"') == 1
    assert "cdn.jsdelivr.net" not in response.text


async def test_preview_bundle_uses_one_live_nonce_under_csp() -> None:
    app = App(
        AppConfig(
            csp_nonce_enabled=True,
            htmx=True,
            htmx_version=HTMX4_PREVIEW_VERSION,
        )
    )

    @app.route("/")
    def index():
        return "<html><body>preview</body></html>"

    async with TestClient(app) as client:
        response = await client.get("/")

    csp = response.header("content-security-policy") or ""
    match = re.search(r"'nonce-([^']+)'", csp)
    assert match is not None
    nonce = match.group(1)
    preview_tags = re.findall(
        rf'<script[^>]+nonce="{re.escape(nonce)}"[^>]+data-chirp-htmx-tier="4-preview"[^>]*>',
        response.text,
    )
    assert len(preview_tags) == 3


@pytest.mark.parametrize("version", [HTMX4_PREVIEW_VERSION, HTMX4_GA_VERSION])
async def test_preview_bundle_rewrites_streaming_html_in_order(tmp_path, version: str) -> None:
    from chirp import Stream

    (tmp_path / "stream.html").write_text(
        "<!doctype html><html><body>stream</body></html>",
        encoding="utf-8",
    )
    app = App(
        AppConfig(
            htmx=True,
            htmx_version=version,
            template_dir=tmp_path,
        )
    )

    @app.route("/")
    def index():
        return Stream("stream.html")

    async with TestClient(app) as client:
        response = await client.get("/")

    assert response.text.count('data-chirp-htmx-tier="4-preview"') == 4
    assert response.text.count(f'data-chirp-htmx-version="{version}"') == 4
    assert response.text.index("htmx.min.js") < response.text.index("htmx-2-compat.min.js")
    assert response.text.index("htmx-2-compat.min.js") < response.text.index("hx-sse.min.js")
    assert response.text.index("hx-sse.min.js") < response.text.index("</body>")


def test_freeze_publishes_one_manifest_under_concurrent_callers() -> None:
    app = App(AppConfig(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION))

    @app.route("/")
    def index():
        return "ok"

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _index: app.freeze(), range(32)))

    manifest = app._runtime_state.htmx_manifest
    assert manifest is not None
    assert manifest.tier == "4-preview"
    assert app._runtime_state.frozen is True
