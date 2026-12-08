"""Serve the pinned htmx bundle from this package instead of the CDN.

Chirp's managed htmx injection points at jsDelivr by default. A desktop window
has to keep working with no network, so ``prepare_assets`` verifies the pinned
files shipped in ``vendor/``, binds their same-origin path before freeze, and
serves them through ``StaticFiles``. Managed page injection then uses those
local paths automatically. The ``desktop_htmx()`` template global remains
available for compatibility with existing desktop templates.
"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from chirp import App
from chirp.app.htmx_manifest import compile_htmx_manifest
from chirp.middleware.csp_nonce import csp_nonce
from chirp.middleware.static import StaticFiles
from chirp.server.htmx import htmx_manifest_snippet

HTMX_VERSION = "4.0.2"


def vendor_directory() -> Path:
    """Return the on-disk htmx pin shipped with this package."""
    return Path(__file__).resolve().parent / "vendor" / f"htmx-{HTMX_VERSION}"


def prepare_assets(app: App) -> None:
    """Install local htmx before the app freezes. No-op when htmx is off."""
    if not app.config.htmx:
        return
    version = app.config.htmx_version
    if version != HTMX_VERSION:
        raise ValueError(
            f"Chirp Desktop bundles htmx {HTMX_VERSION}. The app requests {version!r}. "
            "Choose the bundled version or configure self-hosted assets in the app."
        )
    directory = vendor_directory()
    manifest = compile_htmx_manifest(enabled=True, version=version)
    prefix = f"/_desktop/assets/htmx-{version}"
    for asset in manifest.assets:
        relative = asset.url.split(f"/htmx.org@{version}/", 1)[1]
        path = directory / relative
        digest = sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
        if digest != asset.sha256:
            raise ValueError(
                f"Bundled htmx asset {relative} is missing or damaged. "
                "Reinstall bengal-chirp-desktop."
            )
    app.add_middleware(StaticFiles(directory=directory, prefix=prefix))
    app.bind_config(replace(app.config, htmx_asset_prefix=prefix))

    local = compile_htmx_manifest(enabled=True, version=version, asset_prefix=prefix)

    @app.template_global("desktop_htmx")
    def desktop_htmx() -> str:
        return htmx_manifest_snippet(local, nonce=csp_nonce())
