"""``chirp --version`` — report chirp and key dependency versions.

A stale install is invisible until it errors at runtime (e.g. a missing
``url_for`` template global from a chirp predating that feature). ``chirp
--version`` surfaces the installed chirp version alongside its tightly coupled
runtime dependencies — kida and pounce — plus the Python build, so a mismatched
environment is obvious before it bites.

``chirp --version --json`` prints the same numbers as schema ``chirp.version/1``.
The human line adds a Kida dialect clause when ``dialect_id`` is known.
``dialect_digest`` stays null until Kida publishes it (kida#395); this module
does not hash a digest.

The version string mirrors the Environment panel on the debug error page
(``chirp.server.debug.renderers``).
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass
from types import ModuleType
from typing import Any

# Current Kida dialect until kida#395 publishes a manifest. Prefer Kida's own
# ``dialect_id`` when the installed package exposes one.
_FALLBACK_DIALECT_ID = "kida-1"
_METADATA_SENTINELS = frozenset({"0.0.0-dev", "0.0.0.dev", "0.0.0+dev"})
_EMBEDDED_VERSION_ATTRS = ("EMBEDDED_VERSION", "VERSION")
_DIALECT_ID_ATTRS = ("dialect_id", "DIALECT_ID")
_DIALECT_DIGEST_ATTRS = ("dialect_digest", "DIALECT_DIGEST")
_DIALECT_MODULES = ("kida.dialect", "kida.syntax")

VERSION_SCHEMA = "chirp.version/1"


@dataclass(frozen=True, slots=True)
class VersionFacts:
    """Numbers shared by the human ``--version`` line and ``chirp.version/1``."""

    chirp: str
    kida: str
    pounce: str
    python: str
    free_threaded: bool
    dialect_id: str | None
    dialect_digest: str | None
    metadata_missing: tuple[str, ...]


def _string_attr(module: ModuleType, names: tuple[str, ...]) -> str | None:
    for name in names:
        value = getattr(module, name, None)
        if isinstance(value, str) and value:
            return value
    return None


def _is_sentinel(value: str) -> bool:
    return value in _METADATA_SENTINELS


def _import_module(module_name: str) -> ModuleType | None:
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _embedded_version(module: ModuleType | None) -> str | None:
    if module is None:
        return None
    return _string_attr(module, _EMBEDDED_VERSION_ATTRS)


def _module_version(module: ModuleType | None) -> str:
    if module is None:
        return "unknown"
    value = getattr(module, "__version__", "unknown")
    return value if isinstance(value, str) and value else "unknown"


def _package_version(dist_name: str, module_name: str) -> tuple[str, bool]:
    """Resolve one dependency version.

    An embedded ``VERSION`` or ``EMBEDDED_VERSION`` constant wins over package
    metadata, so a future Kida build that bakes its version into the module
    reports that constant. Otherwise metadata wins, then ``__version__``.
    A ``0.0.0-dev`` style sentinel is reported with ``metadata_missing``.
    """
    from importlib.metadata import PackageNotFoundError, version

    module = _import_module(module_name)
    embedded = _embedded_version(module)
    if embedded is not None:
        return embedded, _is_sentinel(embedded)
    try:
        resolved = version(dist_name)
    except PackageNotFoundError:
        resolved = _module_version(module)
        return resolved, _is_sentinel(resolved)
    return resolved, _is_sentinel(resolved)


def _free_threaded() -> bool:
    gil_enabled = getattr(sys, "_is_gil_enabled", None)
    if not callable(gil_enabled):
        return False
    return not bool(gil_enabled())


def _dialect_from_kida() -> tuple[str | None, str | None]:
    """Read Kida's published dialect id and digest, if this install has them.

    ``dialect_digest`` is copied only from a public attribute. Nothing here
    hashes templates or source to invent a digest.
    """
    modules: list[ModuleType] = []
    kida = _import_module("kida")
    if kida is not None:
        modules.append(kida)
    for name in _DIALECT_MODULES:
        module = _import_module(name)
        if module is not None:
            modules.append(module)
    dialect_id: str | None = None
    digest: str | None = None
    for module in modules:
        if dialect_id is None:
            dialect_id = _string_attr(module, _DIALECT_ID_ATTRS)
        if digest is None:
            digest = _string_attr(module, _DIALECT_DIGEST_ATTRS)
    return dialect_id, digest


def version_facts() -> VersionFacts:
    """Collect the versions the human line and the JSON document share."""
    import chirp

    chirp_version = getattr(chirp, "__version__", "unknown")
    if not isinstance(chirp_version, str) or not chirp_version:
        chirp_version = "unknown"
    kida_version, kida_missing = _package_version("kida-templates", "kida")
    pounce_version, pounce_missing = _package_version("bengal-pounce", "pounce")
    dialect_id, dialect_digest = _dialect_from_kida()
    if dialect_id is None:
        dialect_id = _FALLBACK_DIALECT_ID
    missing: list[str] = []
    if _is_sentinel(chirp_version):
        missing.append("chirp")
    if kida_missing:
        missing.append("kida")
    if pounce_missing:
        missing.append("pounce")
    return VersionFacts(
        chirp=chirp_version,
        kida=kida_version,
        pounce=pounce_version,
        python=sys.version.split()[0],
        free_threaded=_free_threaded(),
        dialect_id=dialect_id,
        dialect_digest=dialect_digest,
        metadata_missing=tuple(missing),
    )


def _annotate(name: str, value: str, missing: tuple[str, ...]) -> str:
    if name in missing:
        return f"{value} [metadata missing]"
    return value


def version_report(facts: VersionFacts | None = None) -> str:
    """Build the one-line ``chirp --version`` report.

    Example::

        chirp 0.11.1 (kida 0.13.0, bengal-pounce 0.9.3, Python 3.14.2, dialect kida-1)
    """
    resolved = facts if facts is not None else version_facts()
    dialect = f", dialect {resolved.dialect_id}" if resolved.dialect_id else ""
    return (
        f"chirp {_annotate('chirp', resolved.chirp, resolved.metadata_missing)} "
        f"(kida {_annotate('kida', resolved.kida, resolved.metadata_missing)}, "
        f"bengal-pounce {_annotate('pounce', resolved.pounce, resolved.metadata_missing)}, "
        f"Python {resolved.python}{dialect})"
    )


def version_document(facts: VersionFacts | None = None) -> dict[str, Any]:
    """Return the ``chirp.version/1`` document.

    The version fields match :func:`version_report`. ``dialect_digest`` is null
    until Kida exposes one.
    """
    resolved = facts if facts is not None else version_facts()
    document: dict[str, Any] = {
        "schema": VERSION_SCHEMA,
        "chirp": resolved.chirp,
        "kida": resolved.kida,
        "pounce": resolved.pounce,
        "python": resolved.python,
        "free_threaded": resolved.free_threaded,
        "dialect_id": resolved.dialect_id,
        "dialect_digest": resolved.dialect_digest,
    }
    if resolved.metadata_missing:
        document["metadata_missing"] = list(resolved.metadata_missing)
    return document


def versions_block(facts: VersionFacts | None = None) -> dict[str, Any]:
    """Return the version fields without the ``chirp.version/1`` schema key."""
    document = version_document(facts)
    document.pop("schema")
    return document


def version_json_text(facts: VersionFacts | None = None) -> str:
    """Serialize :func:`version_document` for ``chirp --version --json``."""
    import json

    return json.dumps(version_document(facts), indent=2) + "\n"
