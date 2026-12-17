"""Diagnostic ownership: who can act on a contract issue.

Every :class:`~chirp.contracts.types.ContractIssue` carries an
:class:`Owner`.  Ownership is decided from where the thing a diagnostic is
about actually lives, never from its name:

* a template's origin is the filename its Kida loader reports.  A
  ``FileSystemLoader`` reports the file path; a ``PackageLoader`` reports
  ``<package>/<package path>/<name>``.
* a route's origin is the source file of the module that defines its handler.
* an origin inside one of the app's owned roots belongs to the app; an origin
  inside Chirp's own package belongs to Chirp; any other origin belongs to a
  framework or library built on Chirp.

Templates with no origin (``DictLoader``, ``FunctionLoader``) and diagnostics
about the app as a whole (configuration, middleware, setup) belong to the app,
which chose that configuration.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import inspect
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .types import ContractIssue, Owner

_CHIRP_PACKAGE_ROOT = Path(__file__).resolve().parent.parent


def default_owned_roots(template_dir: str | Path | None) -> tuple[Path, ...]:
    """Return the app root implied by *template_dir*.

    A relative ``template_dir`` is resolved against the working directory, as
    the template loader resolves it.  The owned root is the directory that
    holds ``template_dir``: the project root for the usual ``templates/`` or
    ``pages/`` layout.  An app without a ``template_dir`` owns the working
    directory it runs from.
    """
    if template_dir is None:
        return (Path.cwd().resolve(),)
    return (Path(template_dir).resolve().parent,)


def _resolved_roots(roots: Iterable[str | Path]) -> tuple[Path, ...]:
    return tuple(Path(root).resolve() for root in roots)


def _is_within(path: Path, roots: Iterable[Path]) -> bool:
    return any(path == root or root in path.parents for root in roots)


def _package_root(package: str) -> Path | None:
    """Return the directory of top-level *package* without importing it."""
    top_level = package.split(".", 1)[0].split("/", 1)[0]
    if not top_level.isidentifier():
        return None
    try:
        spec = importlib.util.find_spec(top_level)
    except ImportError, ValueError:
        return None
    if spec is None:
        return None
    locations = list(spec.submodule_search_locations or ())
    if locations:
        return Path(locations[0]).resolve()
    if spec.origin and spec.origin not in {"built-in", "frozen"}:
        return Path(spec.origin).resolve().parent
    return None


def owner_of_path(path: Path, owned_roots: Iterable[Path]) -> Owner:
    """Classify a filesystem *path* by which tree contains it."""
    resolved = path.resolve()
    if _is_within(resolved, owned_roots):
        return Owner.APP
    if _is_within(resolved, (_CHIRP_PACKAGE_ROOT,)):
        return Owner.CHIRP
    return Owner.FRAMEWORK


def owner_of_origin(filename: str | None, owned_roots: Iterable[Path]) -> Owner:
    """Classify the origin a Kida loader reported for one template."""
    roots = tuple(owned_roots)
    if not filename or filename.startswith("<"):
        return Owner.APP
    path = Path(os.fsdecode(filename))
    if path.is_absolute() or path.is_file():
        return owner_of_path(path, roots)
    # PackageLoader provenance: "<package>/<package path>/<name>".
    package_root = _package_root(filename)
    if package_root is None:
        return Owner.FRAMEWORK
    rest = filename.split("/", 1)[1] if "/" in filename else ""
    top_level = filename.split("/", 1)[0]
    package_parts = top_level.split(".")[1:]
    candidate = package_root.joinpath(*package_parts, rest) if rest else package_root
    return owner_of_path(candidate if candidate.exists() else package_root, roots)


def _handler_file(handler: object) -> Path | None:
    module = inspect.getmodule(handler)
    filename = getattr(module, "__file__", None)
    if not filename:
        filename = getattr(handler, "__file__", None)
    if not filename and callable(handler):
        try:
            filename = inspect.getsourcefile(handler)
        except TypeError:
            return None
    return Path(filename) if filename else None


class OwnershipIndex:
    """Origins of every template and route, classified once per check."""

    __slots__ = ("_owned_roots", "_routes", "_templates")

    def __init__(
        self,
        *,
        owned_roots: Iterable[str | Path],
        template_origins: Mapping[str, str | None],
        route_files: Mapping[str, Path],
    ) -> None:
        self._owned_roots = _resolved_roots(owned_roots)
        self._templates = {
            name: owner_of_origin(origin, self._owned_roots)
            for name, origin in template_origins.items()
        }
        self._routes = {
            path: owner_of_path(file, self._owned_roots) for path, file in route_files.items()
        }

    def template_owner(self, name: str) -> Owner:
        return self._templates.get(name, Owner.APP)

    def route_owner(self, path: str) -> Owner:
        owner = self._routes.get(path)
        if owner is not None:
            return owner
        # Issues may name a concrete URL for a parametric route.
        best: tuple[int, Owner] | None = None
        for pattern, candidate in self._routes.items():
            prefix = pattern.split("{", 1)[0]
            if (
                "{" in pattern
                and path.startswith(prefix)
                and (best is None or len(prefix) > best[0])
            ):
                best = (len(prefix), candidate)
        return best[1] if best is not None else Owner.APP

    def issue_owner(self, issue: ContractIssue) -> Owner:
        if issue.owner is not None:
            return issue.owner
        if issue.template is not None and issue.template in self._templates:
            return self._templates[issue.template]
        if issue.route is not None:
            return self.route_owner(issue.route)
        return Owner.APP

    def assign(self, issues: Iterable[ContractIssue]) -> list[ContractIssue]:
        """Return *issues* with every ``owner`` filled in."""
        return [
            issue
            if issue.owner is not None
            else dataclasses.replace(issue, owner=self.issue_owner(issue))
            for issue in issues
        ]


def build_ownership_index(
    *,
    owned_roots: Iterable[str | Path],
    template_origins: Mapping[str, str | None],
    router: Any,
    discovered_routes: Iterable[Any] = (),
) -> OwnershipIndex:
    """Collect route origins from the router and page discovery."""
    route_files: dict[str, Path] = {}
    for route in getattr(router, "routes", ()):
        handler = getattr(route, "page_source_handler", None) or getattr(route, "handler", None)
        file = _handler_file(handler) if handler is not None else None
        if file is not None:
            route_files.setdefault(route.path, file)
    for page in discovered_routes:
        handler = getattr(page, "handler", None)
        file = _handler_file(handler) if handler is not None else None
        url_path = getattr(page, "url_path", None)
        if file is not None and isinstance(url_path, str):
            route_files[url_path] = file
    return OwnershipIndex(
        owned_roots=owned_roots,
        template_origins=template_origins,
        route_files=route_files,
    )
