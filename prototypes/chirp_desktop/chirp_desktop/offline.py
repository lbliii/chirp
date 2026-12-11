"""Turn on Chirp's offline managed-asset bundle for a desktop window."""

from __future__ import annotations

from dataclasses import replace

from chirp import App


def enable_bundled_assets(app: App) -> None:
    """Serve Chirp's pinned htmx and Alpine files from the app.

    ``python app.py`` never calls this. A desktop launch does, unless the app
    already hosts managed htmx at ``htmx_asset_prefix``. An explicit ``cdn``
    setting on that launch is switched to ``bundle`` so the window does not
    request a CDN. ``htmx_asset_prefix`` keeps the URLs the app already owns.
    """
    config = app.config
    if config.htmx_asset_prefix is not None or config.managed_assets == "bundle":
        return
    app.bind_config(replace(config, managed_assets="bundle"))
