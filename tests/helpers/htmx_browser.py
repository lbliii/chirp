"""Load the real pinned browser releases without relying on a live CDN."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Page

HTMX_GA = "4.0.2"
HTMX_ROLLBACK = "2.0.10"
HTMX_OLD_SSE_URL = "https://unpkg.com/htmx-ext-sse@2.2.2/sse.js"
CDN_ROOT = "https://cdn.jsdelivr.net/npm/htmx.org@"
_ASSET_ROOT = (
    Path(__file__).resolve().parents[2] / "examples/standalone/devtools_htmx4/browser_assets"
)
_DIGESTS = {
    HTMX_GA: {
        "dist/htmx.min.js": "fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd",
        "dist/ext/htmx-2-compat.min.js": (
            "e98eff067af00002b0cd8b37c73e42f8d6a7266df3d3aa4c2874234430db2bf6"
        ),
        "dist/ext/hx-sse.min.js": "650d88a96a017a50ca0e16ffcf8663ca9ebd12a7e2e73ab22086540e5924ce5f",
    },
    HTMX_ROLLBACK: {
        "dist/htmx.min.js": "71ea67185bfa8c98c39d31717c6fce5d852370fcdfd129db4543774d3145c0de",
    },
}
_OLD_SSE_SHA = "83eca6fa0611fe2b0bf1700b424b88b5eced38ef448ef9760a2ea08fbc875611"


def _read_asset(path: str, sha256: str) -> bytes:
    payload = (_ASSET_ROOT / path).read_bytes()
    assert hashlib.sha256(payload).hexdigest() == sha256, path
    return payload


def htmx_browser_assets(version: str) -> dict[str, bytes]:
    assets = {
        f"{CDN_ROOT}{version}/{name}": _read_asset(f"{version}/{name}", digest)
        for name, digest in _DIGESTS[version].items()
    }
    if version == HTMX_ROLLBACK:
        assets[HTMX_OLD_SSE_URL] = _read_asset("sse-2.2.2/sse.js", _OLD_SSE_SHA)
    return assets


def chirpui_browser_assets() -> dict[str, bytes]:
    assets = htmx_browser_assets(HTMX_GA)
    alpine_dir = Path(__file__).parents[1] / "cli/browser_assets/alpine-3.15.8"
    alpine_digests = {
        (
            "alpinejs",
            "cdn.min.js",
        ): "899842782a7fd16fcc2d7a7c877ff9ec159394044c87b158b2ef132786606932",
        (
            "@alpinejs/mask",
            "mask.min.js",
        ): "abc24912432a6b23deea5b6facab7d42cebee9addef12940c52beafa97186cc8",
        (
            "@alpinejs/intersect",
            "intersect.min.js",
        ): "b1abfbdea4404f7101de26ef6e2e65f4efae73be7b3302141eecf27def68560e",
        (
            "@alpinejs/focus",
            "focus.min.js",
        ): "688e5cd6daf9f0e496a3cc57a11496f6ba47937818289d7ec4f8ead5102ea9a9",
    }
    for (package, filename), digest in alpine_digests.items():
        content = (alpine_dir / filename).read_bytes()
        assert hashlib.sha256(content).hexdigest() == digest
        assets[f"https://cdn.jsdelivr.net/npm/{package}@3.15.8/dist/cdn.min.js"] = content
    return assets


def route_browser_assets(
    page: Page, base_url: str, assets: dict[str, bytes]
) -> tuple[list[str], list[str]]:
    loaded: list[str] = []
    unexpected: list[str] = []
    origin = base_url.rstrip("/") + "/"

    def handle(route) -> None:
        url = route.request.url
        if url in assets:
            loaded.append(url)
            route.fulfill(body=assets[url], content_type="text/javascript")
        else:
            unexpected.append(url)
            route.abort()

    page.route(lambda url: not url.startswith(origin), handle)
    return loaded, unexpected
