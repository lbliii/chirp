"""Pinned htmx and Alpine files served by Chirp when ``managed_assets`` is ``bundle``.

The bytes live in ``chirp/managed_assets``. ``PROVENANCE.md`` there records the
npm tarball URL and sha256 for each file. Startup refuses to run when a
catalog file is missing or the digest does not match. There is no CDN fallback.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from chirp.app.htmx_manifest import (
    HTMX4_PREVIEW_PINS,
    HTMX_ROLLBACK_SHA256,
    HTMX_ROLLBACK_VERSION,
    htmx4_preview_manifest,
    is_htmx4_version,
)
from chirp.errors import ConfigurationError

BUNDLE_PREFIX = "/_chirp/assets"
LONG_CACHE = "public, max-age=31536000, immutable"
CDN_SCRIPT_ORIGINS = "https://unpkg.com https://cdn.jsdelivr.net"
HTMX2_LAYOUT_CORE = "https://cdn.jsdelivr.net/npm/htmx.org@2.0.10/dist/htmx.min.js"
HTMX2_LAYOUT_SSE = "https://unpkg.com/htmx-ext-sse@2.2.2/sse.js"
HTMX_EXT_SSE_RELATIVE = "htmx-ext-sse@2.2.2/sse.js"
HTMX_EXT_SSE_SHA256 = "83eca6fa0611fe2b0bf1700b424b88b5eced38ef448ef9760a2ea08fbc875611"
_ALPINE_VERSION = "3.15.8"
_ALPINE_SHA256 = {
    f"alpinejs@{_ALPINE_VERSION}/dist/cdn.min.js": (
        "899842782a7fd16fcc2d7a7c877ff9ec159394044c87b158b2ef132786606932"
    ),
    f"@alpinejs/csp@{_ALPINE_VERSION}/dist/cdn.min.js": (
        "87df87078f7b3a880e91eef7fb0866f5086de52f9289bc96503608311810a7fc"
    ),
    f"@alpinejs/mask@{_ALPINE_VERSION}/dist/cdn.min.js": (
        "abc24912432a6b23deea5b6facab7d42cebee9addef12940c52beafa97186cc8"
    ),
    f"@alpinejs/intersect@{_ALPINE_VERSION}/dist/cdn.min.js": (
        "b1abfbdea4404f7101de26ef6e2e65f4efae73be7b3302141eecf27def68560e"
    ),
    f"@alpinejs/focus@{_ALPINE_VERSION}/dist/cdn.min.js": (
        "688e5cd6daf9f0e496a3cc57a11496f6ba47937818289d7ec4f8ead5102ea9a9"
    ),
}


@dataclass(frozen=True, slots=True)
class ManagedAsset:
    """One file in the offline catalog."""

    relative: str
    sha256: str


def _npm_relative(url: str) -> str:
    marker = "/npm/"
    index = url.find(marker)
    if index < 0:
        raise RuntimeError(f"Managed asset URL has no npm path: {url}")
    return url[index + len(marker) :]


def _catalog() -> tuple[ManagedAsset, ...]:
    assets: list[ManagedAsset] = []
    for version in HTMX4_PREVIEW_PINS:
        manifest = htmx4_preview_manifest(version)
        if manifest is None:
            raise RuntimeError(f"Missing htmx 4 manifest for {version}")
        for asset in manifest.assets:
            if asset.sha256 is None:
                raise RuntimeError(f"htmx {version} {asset.role} has no sha256")
            assets.append(ManagedAsset(_npm_relative(asset.url), asset.sha256))
    assets.append(
        ManagedAsset(
            f"htmx.org@{HTMX_ROLLBACK_VERSION}/dist/htmx.min.js",
            HTMX_ROLLBACK_SHA256,
        )
    )
    assets.append(ManagedAsset(HTMX_EXT_SSE_RELATIVE, HTMX_EXT_SSE_SHA256))
    assets.extend(ManagedAsset(relative, digest) for relative, digest in _ALPINE_SHA256.items())
    return tuple(assets)


CATALOG: tuple[ManagedAsset, ...] = _catalog()
_BY_RELATIVE = {asset.relative: asset for asset in CATALOG}


def bundle_directory() -> Path:
    """Return the on-disk directory of pinned files shipped in this package."""
    return Path(str(files("chirp").joinpath("managed_assets")))


def verify_managed_bundle(directory: Path | None = None) -> None:
    """Fail startup when a catalog file is missing or its sha256 does not match."""
    root = bundle_directory() if directory is None else directory
    for asset in CATALOG:
        path = root / asset.relative
        if not path.is_file():
            raise ConfigurationError(
                f"Managed asset {asset.relative} is missing from the offline bundle."
            )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != asset.sha256:
            raise ConfigurationError(
                f"Managed asset {asset.relative} does not match its manifest sha256."
            )


def require_bundled(relative: str) -> None:
    """Fail when the selected pin is not one of the files Chirp ships."""
    if relative not in _BY_RELATIVE:
        raise ConfigurationError(f"Managed asset {relative} is not in the offline bundle.")


def resolved_htmx_asset_prefix(config: object) -> str | None:
    """Return the URL prefix for managed htmx, or None to keep compile's own URL.

    ``cdn`` returns ``htmx_asset_prefix``. ``bundle`` returns the package mount
    for a pin Chirp ships. An unsupported htmx 4 pin returns None so
    ``compile_htmx_manifest`` keeps its existing error.
    """
    managed = getattr(config, "managed_assets", "cdn")
    prefix = getattr(config, "htmx_asset_prefix", None)
    if managed != "bundle":
        return prefix
    if not getattr(config, "htmx", False):
        return None
    version = str(getattr(config, "htmx_version", ""))
    if is_htmx4_version(version) and htmx4_preview_manifest(version) is None:
        return None
    require_bundled(f"htmx.org@{version}/dist/htmx.min.js")
    return f"{BUNDLE_PREFIX}/htmx.org@{version}"


def require_alpine_bundle(version: str, *, csp: bool) -> None:
    """Fail when the Alpine pin Chirp would inject is not in the catalog."""
    from chirp.server.alpine import PLUGIN_NAMES

    core = (
        f"@alpinejs/csp@{version}/dist/cdn.min.js" if csp else f"alpinejs@{version}/dist/cdn.min.js"
    )
    require_bundled(core)
    for plugin in PLUGIN_NAMES:
        require_bundled(f"@alpinejs/{plugin}@{version}/dist/cdn.min.js")


def alpine_asset_base(managed_assets: str) -> str | None:
    """Return the Alpine script root, or None so injection keeps the CDN root."""
    if managed_assets == "bundle":
        return BUNDLE_PREFIX
    return None


def layout_htmx2_urls(managed_assets: str) -> tuple[str, str]:
    """Return the shell/boost htmx 2 core and SSE extension URLs."""
    if managed_assets != "bundle":
        return HTMX2_LAYOUT_CORE, HTMX2_LAYOUT_SSE
    return (
        f"{BUNDLE_PREFIX}/htmx.org@{HTMX_ROLLBACK_VERSION}/dist/htmx.min.js",
        f"{BUNDLE_PREFIX}/{HTMX_EXT_SSE_RELATIVE}",
    )


def script_origins(managed_assets: str) -> str:
    """Return extra ``script-src`` hosts. Bundle mode adds none."""
    if managed_assets == "bundle":
        return ""
    return CDN_SCRIPT_ORIGINS


def install_managed_assets(middleware_list: list[object], config: object) -> None:
    """Mount the offline catalog after the general ``/_chirp`` static mount.

    The general mount falls through when a file is absent, so this more
    specific mount can serve ``/_chirp/assets/...`` with a long cache.
    """
    if getattr(config, "managed_assets", "cdn") != "bundle":
        return
    from chirp.middleware.static import StaticFiles

    middleware_list.append(
        StaticFiles(
            directory=str(bundle_directory()),
            prefix=BUNDLE_PREFIX,
            cache_control=LONG_CACHE,
        )
    )
