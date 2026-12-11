"""Turn on Chirp's offline managed-asset bundle for a desktop window."""

from __future__ import annotations

from dataclasses import replace

from chirp import App


def bundled_assets_mode(app: App) -> str:
    """Return the managed-asset mode a desktop launch will use.

    ``python app.py`` never calls this. A desktop launch switches ``cdn`` to
    ``bundle`` unless the app already hosts managed htmx at ``htmx_asset_prefix``.
    """
    config = app.config
    if config.htmx_asset_prefix is not None or config.managed_assets == "bundle":
        return config.managed_assets
    return "bundle"


def enable_bundled_assets(app: App) -> None:
    """Serve Chirp's pinned htmx and Alpine files from the app.

    See ``bundled_assets_mode``. An app that already selected ``bundle``, or
    that set ``htmx_asset_prefix``, is left unchanged.
    """
    mode = bundled_assets_mode(app)
    if mode == app.config.managed_assets:
        return
    app.bind_config(replace(app.config, managed_assets=mode))
