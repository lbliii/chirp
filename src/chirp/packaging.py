"""Names and bundle inputs for the Perch distribution.

Not re-exported from ``chirp``. Importing ``chirp`` does not load this module.

``IDENTITY`` is the only name record for that distribution.
``user_data_dir`` is the per-user directory a desktop app should write.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from chirp.app import App


@dataclass(frozen=True, slots=True)
class DesktopIdentity:
    """Names for Perch. Change this object instead of copying the strings."""

    distribution: str = "chirp-perch"
    command: str = "perch"
    deprecated_command: str = "chirp-desktop"
    import_name: str = "chirp_desktop"
    product: str = "Perch"
    cli_group: str = "desktop"
    config_key: str = "perch"
    # Interim nested table from the unreleased supported-mode landing.
    config_parent: str = "chirp"
    config_child: str = "desktop"
    legacy_config_key: str = "chirp-desktop"

    @property
    def config_table(self) -> str:
        """Documented project table, ``[tool.perch]``."""
        return f"[tool.{self.config_key}]"

    @property
    def interim_config_table(self) -> str:
        """Unreleased ``[tool.chirp.desktop]`` table. Accepted with a warning."""
        return f"[tool.{self.config_parent}.{self.config_child}]"

    @property
    def legacy_config_table(self) -> str:
        """Prototype flat table. Accepted with a deprecation warning."""
        return f"[tool.{self.legacy_config_key}]"


IDENTITY = DesktopIdentity()

_BUNDLE_ID = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def user_data_dir(bundle_id: str) -> Path:
    """Return the per-user data directory for a desktop bundle id.

    The directory is not created. Callers create it when they write.

    - macOS: ``~/Library/Application Support/<bundle-id>``
    - Windows: ``%LOCALAPPDATA%/<bundle-id>``
    - other: ``$XDG_DATA_HOME/<bundle-id>`` or ``~/.local/share/<bundle-id>``

    This path is outside the project directory and outside a ``.app`` bundle.
    """
    if not isinstance(bundle_id, str) or _BUNDLE_ID.fullmatch(bundle_id) is None:
        raise ValueError(
            "bundle_id must be a reverse-domain identifier, for example com.example.notes."
        )
    return _user_data_root() / bundle_id


def _user_data_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local)
        return Path.home() / "AppData" / "Local"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg)
    return Path.home() / ".local" / "share"


@dataclass(frozen=True, slots=True)
class BundleRoute:
    """One route the desktop build read from the app."""

    methods: tuple[str, ...]
    path: str


@dataclass(frozen=True, slots=True)
class BundleInputs:
    """Routes, templates, and static files a desktop plan can collect."""

    routes: tuple[BundleRoute, ...]
    template_dirs: tuple[Path, ...]
    static_dir: Path | None
    managed_assets: str
    resource_dirs: tuple[Path, ...] = ()


def collect_bundle(app: App) -> BundleInputs:
    """Read routes, template directories, and the static directory from ``app``.

    Discovery uses the same route preview as ``chirp routes``. It does not freeze
    the app and it does not serve a request.
    """
    from chirp.app.diagnostics import route_table

    discovered = route_table(app, discover=True) or ()
    routes = [BundleRoute(tuple(sorted(route.methods)), route.path) for route in discovered]
    config = app.config
    candidates = [_as_path(config.template_dir)]
    candidates.extend(_as_path(item) for item in config.component_dirs)
    templates = tuple(path for path in candidates if path is not None)
    return BundleInputs(
        routes=tuple(routes),
        template_dirs=templates,
        static_dir=_as_path(config.static_dir),
        managed_assets=str(config.managed_assets),
        resource_dirs=_loader_bundle_dirs(app),
    )


def _loader_bundle_dirs(app: App) -> tuple[Path, ...]:
    """Directories that plugin loaders say a frozen app must carry.

    A loader added with App.add_loader may define bundle_dirs(). It returns
    the folders its templates and data files are read from at request time,
    for example a Plume pages folder with its .plume and JSON files. Loaders
    without the method contribute nothing.
    """
    found: list[Path] = []
    for loader in app._mutable_state.plugin_loaders:
        method = getattr(loader, "bundle_dirs", None)
        if not callable(method):
            continue
        for item in method():
            path = _as_path(item)
            if path is not None and path not in found:
                found.append(path)
    return tuple(found)


def _as_path(value: str | Path | None) -> Path | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return Path(text)


__all__ = [
    "IDENTITY",
    "BundleInputs",
    "BundleRoute",
    "DesktopIdentity",
    "collect_bundle",
    "user_data_dir",
]
