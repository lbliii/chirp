"""Filesystem route discovery for the pages/ directory.

Walks the pages directory tree and discovers:
- ``_layout.html`` files as layout templates
- ``_context.py`` files as context providers
- ``.py`` route files as handler modules

Directory names wrapped in ``{braces}`` become path parameters.
``page.py`` maps to the directory URL; other ``.py`` files append
their stem to the path.

Modeled on Bengal's ContentDiscovery but for routes instead of content.
"""

import importlib.util
import logging
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

from chirp.pages.actions import load_actions
from chirp.pages.types import (
    ActionInfo,
    ContextProvider,
    LayoutChain,
    LayoutInfo,
    LayoutPreset,
    OutletSwapMode,
    PageHandlerFinding,
    PageRoute,
    RouteKind,
    RouteMeta,
)

_logger = logging.getLogger("chirp.pages")

# HTTP method names recognised as handler functions
_HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})


def default_route_name(url_path: str) -> str:
    """Derive a dotted default route name from a URL path.

    Parameter braces are stripped and the param name is kept bare:
    ``/contacts/{contact_id}`` → ``"contacts.contact_id"``.
    Typed params drop the type: ``/{id:int}`` → ``"id"``.
    The root path ``/`` becomes ``"index"`` so every route has a non-empty name.
    """
    segments = [s for s in url_path.strip("/").split("/") if s]
    if not segments:
        return "index"
    cleaned: list[str] = []
    for seg in segments:
        if seg.startswith("{") and seg.endswith("}"):
            inner = seg[1:-1]
            cleaned.append(inner.split(":", 1)[0])
        else:
            cleaned.append(seg)
    return ".".join(cleaned)


# Names that look like handler attempts but aren't recognised
_HANDLER_LIKE = frozenset(
    {
        "GET",
        "POST",
        "PUT",
        "DELETE",
        "PATCH",
        "HEAD",
        "OPTIONS",
        "Get",
        "Post",
        "Put",
        "Delete",
        "Patch",
        "Head",
        "Options",
        "handle",
        "index",
        "view",
        "route",
        "action",
        "dispatch",
    }
)

# Regex to extract layout shell comments from _layout.html
_TARGET_RE = re.compile(r"\{#\s*target:\s*(\S+)\s*#\}")
_PRESET_RE = re.compile(r"\{#\s*preset:\s*(\S+)\s*#\}")
_CHIRPUI_APP_SHELL_EXTENDS_RE = re.compile(
    r"\{%\s*extends\s+[\"']chirpui/app_shell_layout\.html[\"']\s*%\}"
)
_DOMAIN_RE = re.compile(r"\{#\s*domain:\s*(\S+)\s*#\}")
_SHELL_RE = re.compile(r"\{#\s*shell:\s*(\S+)\s*#\}")
_SWAP_SCOPE_RE = re.compile(r"\{#\s*swap_scope:\s*(\S+)\s*#\}")
_OUTLET_RE = re.compile(r"\{#\s*outlet:\s*(\S+)\s*#\}")
_OUTLET_MODE_RE = re.compile(r"\{#\s*outlet_mode:\s*(\S+)\s*#\}")
_FRAMES_RE = re.compile(r"\{#\s*frames:\s*([^#]+?)\s*#\}")

# Regex matching {param} directory names
_PARAM_DIR_RE = re.compile(r"^\{(\w+)\}$")


def discover_pages(
    pages_dir: str | Path,
    *,
    layout_presets: Mapping[str, LayoutPreset] | None = None,
) -> list[PageRoute]:
    """Walk a pages directory and discover all routes.

    Args:
        pages_dir: Path to the ``pages/`` directory.

    Returns:
        List of discovered :class:`PageRoute` objects ready for
        registration with the chirp app.
    """
    routes, _ = discover_pages_with_findings(pages_dir, layout_presets=layout_presets)
    return routes


def discover_pages_with_findings(
    pages_dir: str | Path,
    *,
    layout_presets: Mapping[str, LayoutPreset] | None = None,
    routes_only: bool = False,
    module_cache: dict[Path, ModuleType] | None = None,
) -> tuple[list[PageRoute], list[PageHandlerFinding]]:
    """Walk a pages directory and discover routes plus handler-discovery findings.

    Same as :func:`discover_pages` but also returns a list of
    :class:`PageHandlerFinding` objects describing ``page.py`` files
    that have no recognised handler or define handler-shaped typos.
    Findings are consumed by the ``page_handlers`` contract check.
    """
    root = Path(pages_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Pages directory not found: {root}")

    routes: list[PageRoute] = []
    findings: list[PageHandlerFinding] = []
    _walk_directory(
        root,
        root,
        url_parts=[],
        layouts=[],
        context_providers=[],
        depth=0,
        routes=routes,
        findings=findings,
        layout_presets=layout_presets or {},
        routes_only=routes_only,
        module_cache=module_cache,
    )
    return routes, findings


def _walk_directory(
    directory: Path,
    root: Path,
    *,
    url_parts: list[str],
    layouts: list[LayoutInfo],
    context_providers: list[ContextProvider],
    depth: int,
    routes: list[PageRoute],
    findings: list[PageHandlerFinding],
    layout_presets: Mapping[str, LayoutPreset],
    routes_only: bool,
    module_cache: dict[Path, ModuleType] | None,
) -> None:
    """Recursively walk a directory, discovering routes and layouts.

    Args:
        directory: Current directory being walked.
        root: Root pages directory (for computing template paths).
        url_parts: URL path segments accumulated so far.
        layouts: Layout chain accumulated from parent directories.
        context_providers: Context providers from parent directories.
        depth: Current nesting depth.
        routes: Accumulator for discovered routes.
    """
    # Check for _layout.html at this level
    layout_file = directory / "_layout.html"
    current_layouts = list(layouts)
    if not routes_only and layout_file.is_file():
        meta = _parse_layout_metadata(layout_file, layout_presets=layout_presets)
        template_name = str(layout_file.relative_to(root))
        layout = LayoutInfo(
            template_name=template_name,
            target=meta["target"],
            depth=depth,
            domain_name=meta["domain_name"],
            shell_name=meta["shell_name"],
            swap_scope_name=meta["swap_scope_name"],
            outlet_target_id=meta["outlet_target_id"],
            frame_targets=meta["frame_targets"],
            outlet_mode=meta["outlet_mode"],
        )
        current_layouts.append(layout)

    # Check for _context.py at this level
    current_providers = list(context_providers)
    context_file = directory / "_context.py"
    if not routes_only and context_file.is_file():
        provider = _load_context_provider(context_file, root, depth)
        if provider is not None:
            current_providers.append(provider)

    # Check for _meta.py at this level (not inherited by subdirectories)
    meta_file = directory / "_meta.py"
    route_meta: RouteMeta | None = None
    meta_provider = None
    if not routes_only and meta_file.is_file():
        route_meta, meta_provider = _load_meta(meta_file, root)

    # Check for _actions.py at this level
    actions_file = directory / "_actions.py"
    route_actions: tuple[ActionInfo, ...] = ()
    if not routes_only and actions_file.is_file():
        route_actions = _load_actions(actions_file, root)

    # Check for _viewmodel.py at this level
    viewmodel_file = directory / "_viewmodel.py"
    viewmodel_provider = None
    if not routes_only and viewmodel_file.is_file():
        viewmodel_provider = _load_viewmodel(viewmodel_file, root)

    # Build the layout chain and provider tuple for routes at this level
    layout_chain = LayoutChain(tuple(current_layouts))
    provider_tuple = tuple(current_providers)

    # Single iterdir pass: partition into files and dirs
    files: list[Path] = []
    dirs: list[Path] = []
    for item in directory.iterdir():
        if item.is_file():
            files.append(item)
        elif item.is_dir():
            dirs.append(item)

    # Process .py route files at this level
    for item in sorted(files):
        if item.suffix != ".py":
            continue
        if item.name.startswith("_"):
            continue

        _process_route_file(
            item,
            root,
            url_parts=url_parts,
            layout_chain=layout_chain,
            context_providers=provider_tuple,
            routes=routes,
            findings=findings,
            route_meta=route_meta,
            meta_provider=meta_provider,
            actions=route_actions,
            viewmodel_provider=viewmodel_provider,
            module_cache=module_cache,
        )

    # Recurse into subdirectories
    for item in sorted(dirs):
        if item.name.startswith("_") or item.name.startswith("."):
            continue

        # Check if directory name is a path parameter {param}
        param_match = _PARAM_DIR_RE.match(item.name)
        segment = "{" + param_match.group(1) + "}" if param_match else item.name

        _walk_directory(
            item,
            root,
            url_parts=[*url_parts, segment],
            layouts=current_layouts,
            context_providers=current_providers,
            depth=depth + 1,
            routes=routes,
            findings=findings,
            layout_presets=layout_presets,
            routes_only=routes_only,
            module_cache=module_cache,
        )


def _infer_route_kind(*, has_template: bool, is_param_dir: bool) -> RouteKind:
    """Infer route kind from file combination. Informational only."""
    if not has_template:
        return "action"
    if is_param_dir:
        return "detail"
    return "page"


def _parse_layout_metadata(
    layout_file: Path,
    *,
    layout_presets: Mapping[str, LayoutPreset],
) -> dict[str, Any]:
    """Read ``{# target #}`` and optional shell scope comments from a layout.

    Supported annotations::

        {# preset: preset_name #}
        {# target: element_id #}
        {# domain: navigation_domain #}
        {# shell: shell_name #}
        {# swap_scope: symbolic_name #}
        {# outlet: element_id #}
        {# outlet_mode: compose | replace #}
        {# frames: id1, id2 #}
    """
    content = layout_file.read_text(encoding="utf-8")
    preset_m = _PRESET_RE.search(content)
    preset_name = preset_m.group(1) if preset_m else None
    if (
        preset_name is None
        and _CHIRPUI_APP_SHELL_EXTENDS_RE.search(content)
        and "chirpui-app-shell" in layout_presets
    ):
        preset_name = "chirpui-app-shell"
    preset = _resolve_layout_preset(layout_file, preset_name, layout_presets)

    target_m = _TARGET_RE.search(content)
    target = target_m.group(1) if target_m else (preset.target if preset is not None else "body")

    domain_m = _DOMAIN_RE.search(content)
    domain_name = (
        domain_m.group(1) if domain_m else (preset.domain_name if preset is not None else None)
    )

    shell_m = _SHELL_RE.search(content)
    shell_name = (
        shell_m.group(1) if shell_m else (preset.shell_name if preset is not None else None)
    )

    scope_m = _SWAP_SCOPE_RE.search(content)
    swap_scope_name = (
        scope_m.group(1) if scope_m else (preset.swap_scope_name if preset is not None else None)
    )

    outlet_m = _OUTLET_RE.search(content)
    outlet_target_id = (
        outlet_m.group(1) if outlet_m else (preset.outlet_target_id if preset is not None else None)
    )

    outlet_mode_m = _OUTLET_MODE_RE.search(content)
    outlet_mode = _normalize_outlet_mode(
        outlet_mode_m.group(1)
        if outlet_mode_m
        else (preset.outlet_mode if preset is not None else None)
    )

    frames_m = _FRAMES_RE.search(content)
    frame_targets: frozenset[str] | None = None
    if frames_m:
        raw = frames_m.group(1)
        parts = [p.strip().lstrip("#") for p in raw.replace(",", " ").split() if p.strip()]
        frame_targets = frozenset(parts) if parts else None
    elif preset is not None:
        frame_targets = preset.frame_targets

    return {
        "target": target,
        "domain_name": domain_name,
        "shell_name": shell_name,
        "swap_scope_name": swap_scope_name,
        "outlet_target_id": outlet_target_id,
        "frame_targets": frame_targets,
        "outlet_mode": outlet_mode,
    }


def _resolve_layout_preset(
    layout_file: Path,
    preset_name: str | None,
    layout_presets: Mapping[str, LayoutPreset],
) -> LayoutPreset | None:
    """Resolve a named layout preset or raise for unknown names."""
    if preset_name is None:
        return None
    preset = layout_presets.get(preset_name)
    if preset is not None:
        return preset
    msg = (
        f"Unknown layout preset {preset_name!r} in {layout_file}. "
        "Register it with app.register_layout_preset(...) before mount_pages()."
    )
    raise ValueError(msg)


def _normalize_outlet_mode(raw: str | OutletSwapMode | None) -> OutletSwapMode:
    """Normalize ``{# outlet_mode: #}`` token to a known mode."""
    if not raw:
        return "compose"
    mode = raw.strip().lower() if isinstance(raw, str) else raw
    if mode == "replace":
        return "replace"
    return "compose"


def _load_viewmodel(viewmodel_file: Path, root: Path) -> Any:
    """Load viewmodel() function from _viewmodel.py."""
    try:
        rel = viewmodel_file.parent.relative_to(root)
        path_slug = "_".join(rel.parts).replace("{", "_").replace("}", "_") if rel.parts else "root"
    except ValueError:
        path_slug = "root"
    module_name = f"_chirp_vm_{path_slug}"

    spec = importlib.util.spec_from_file_location(module_name, viewmodel_file)
    if spec is None or spec.loader is None:
        return None

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise

    func = getattr(module, "viewmodel", None)
    if func is None or not callable(func):
        return None
    return func


def _load_actions(actions_file: Path, root: Path) -> tuple[ActionInfo, ...]:
    """Load @action decorated functions from _actions.py."""
    try:
        rel = actions_file.parent.relative_to(root)
        path_slug = "_".join(rel.parts).replace("{", "_").replace("}", "_") if rel.parts else "root"
    except ValueError:
        path_slug = "root"
    module_name = f"_chirp_actions_{path_slug}"

    spec = importlib.util.spec_from_file_location(module_name, actions_file)
    if spec is None or spec.loader is None:
        return ()

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise

    return load_actions(module)


def _load_meta(meta_file: Path, root: Path) -> tuple[RouteMeta | None, Any]:
    """Load RouteMeta from a _meta.py file.

    Checks for META constant first, then meta() callable.
    Returns (meta, meta_provider) — one will be set, the other None.
    Raises ValueError if _meta.py has neither META nor meta().
    """
    try:
        rel = meta_file.parent.relative_to(root)
        path_slug = "_".join(rel.parts).replace("{", "_").replace("}", "_") if rel.parts else "root"
    except ValueError:
        path_slug = "root"
    module_name = f"_chirp_meta_{path_slug}"

    spec = importlib.util.spec_from_file_location(module_name, meta_file)
    if spec is None or spec.loader is None:
        msg = f"Cannot load _meta.py: {meta_file}"
        raise ValueError(msg)

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise

    static_meta = getattr(module, "META", None)
    meta_func = getattr(module, "meta", None)

    if static_meta is not None:
        if isinstance(static_meta, RouteMeta):
            return (normalize_route_meta(static_meta), None)
        if isinstance(static_meta, dict):
            return (dict_to_route_meta(static_meta), None)
        msg = f"_meta.py META must be RouteMeta or dict, got {type(static_meta).__name__}"
        raise ValueError(msg)

    if meta_func is not None and callable(meta_func):
        return (None, meta_func)

    msg = f"_meta.py at {meta_file} must define META or meta()"
    raise ValueError(msg)


# The single shared site that parses ``RouteMeta``-shaped data from BOTH static
# ``META`` dicts (here) and dynamic ``meta()`` dict results
# (``chirp.pages.shell_context``). Keeping one implementation closes the security
# gap where a dynamic ``meta()`` returning structured ``auth`` (a dict or
# ``AuthSpec``) was silently dropped because only the static path normalized it.
def dict_to_route_meta(d: dict[str, Any]) -> RouteMeta:
    """Convert a meta dict to a normalized ``RouteMeta``, filling provided keys.

    ``auth`` accepts a plain ``str`` (back-compatible), a structured
    :class:`~chirp.pages.types.AuthSpec`, or a ``dict`` that constructs an
    ``AuthSpec`` (e.g. ``{"permissions": ["a", "b"], "mode": "any"}``). The
    result is canonicalized so the request-time gate is allocation-free.
    """
    return RouteMeta(
        title=d.get("title"),
        section=d.get("section"),
        breadcrumb_label=d.get("breadcrumb_label"),
        shell_mode=d.get("shell_mode"),
        auth=_coerce_auth(d.get("auth")),
        cache=d.get("cache"),
        tags=tuple(d.get("tags", ())) if isinstance(d.get("tags"), (list, tuple)) else (),
    )


def _coerce_auth(value: Any) -> Any:
    """Coerce a raw ``auth`` value to the canonical ``AuthSpec | None`` shape.

    - ``dict`` -> ``AuthSpec`` built from
      ``permissions``/``mode``/``policy``/``scopes`` (a dict auth is always a
      *declared* gate; an ``AuthSpec`` always requires authentication, so there
      is no ``required`` key). ``scopes`` is the machine-token axis, parallel to
      ``permissions``.
    - ``str`` / ``AuthSpec`` / ``None`` -> normalized via the shared core so the
      runtime meaning of every legacy string is preserved exactly.

    A ``dict`` ``mode`` other than ``"all"`` / ``"any"`` raises ``ValueError`` at
    coercion time (discovery for static ``META``, request time for dynamic
    ``meta()``) — fail loud rather than silently degrading an invalid mode.
    """
    from chirp.pages.types import AuthSpec
    from chirp.security.auth_core import normalize_auth_spec

    if isinstance(value, dict):
        permissions = value.get("permissions", ())
        if isinstance(permissions, (list, tuple)):
            permissions = tuple(str(p) for p in permissions)
        else:
            permissions = (str(permissions),)
        scopes = value.get("scopes", ())
        if isinstance(scopes, (list, tuple)):
            scopes = tuple(str(s) for s in scopes)
        else:
            scopes = (str(scopes),)
        mode = value.get("mode", "all")
        if mode not in ("all", "any"):
            msg = (
                f"Invalid auth mode {mode!r}: must be 'all' or 'any'. "
                "Fix the _meta.py auth declaration."
            )
            raise ValueError(msg)
        return AuthSpec(
            permissions=permissions,
            mode=mode,
            policy=value.get("policy"),
            scopes=scopes,
        )
    return normalize_auth_spec(value)


def normalize_route_meta(meta: RouteMeta | None) -> RouteMeta | None:
    """Return *meta* with ``auth`` canonicalized to ``AuthSpec | None``.

    Applied at discovery time (static ``META``) and at request time for dynamic
    ``meta()`` results, so the request-time gate
    (:func:`chirp.pages.auth_gate.enforce_route_meta_auth`) never re-allocates a
    spec and reserved-token confusion (``"Required"`` / ``" required "`` / ``""``)
    surfaces as a startup ``auth_spec`` issue rather than a silent 403. Returns
    *meta* unchanged when ``auth`` is already canonical (allocation-free).
    """
    if meta is None:
        return None
    coerced = _coerce_auth(meta.auth)
    if coerced is meta.auth:
        return meta
    import dataclasses

    return dataclasses.replace(meta, auth=coerced)


def _load_context_provider(context_file: Path, root: Path, depth: int) -> ContextProvider | None:
    """Load a context() function from a _context.py file.

    Uses path-based module names (_chirp_ctx_collections, etc.) so sibling
    directories do not overwrite each other in sys.modules.

    Returns None if the module doesn't export a ``context`` function.
    """
    try:
        rel = context_file.parent.relative_to(root)
        path_slug = "_".join(rel.parts).replace("{", "_").replace("}", "_") if rel.parts else "root"
    except ValueError:
        path_slug = "root"
    module_name = f"_chirp_ctx_{path_slug}"

    spec = importlib.util.spec_from_file_location(module_name, context_file)
    if spec is None or spec.loader is None:
        return None

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise

    func = getattr(module, "context", None)
    if func is None or not callable(func):
        return None

    return ContextProvider(
        module_path=str(context_file),
        func=func,
        depth=depth,
    )


def _process_route_file(
    file: Path,
    root: Path,
    *,
    url_parts: list[str],
    layout_chain: LayoutChain,
    context_providers: tuple[ContextProvider, ...],
    routes: list[PageRoute],
    findings: list[PageHandlerFinding],
    route_meta: RouteMeta | None = None,
    meta_provider: Any = None,
    actions: tuple[ActionInfo, ...] = (),
    viewmodel_provider: Any = None,
    module_cache: dict[Path, ModuleType] | None = None,
) -> None:
    """Load a route .py file and extract handler functions.

    ``page.py`` maps to the directory URL.  Other files append their
    stem to the URL path.

    Handler functions are named after HTTP methods: ``get``, ``post``, etc.
    """
    # Load the module
    module = module_cache.get(file) if module_cache is not None else None
    if module is None:
        module_name = f"_page_{file.stem}_{id(file)}"
        spec = importlib.util.spec_from_file_location(module_name, file)
        if spec is None or spec.loader is None:
            return
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        if module_cache is not None:
            module_cache[file] = module

    # Infer route kind
    sibling_html = file.with_suffix(".html")
    is_param_dir = any(_PARAM_DIR_RE.match(p) for p in url_parts)
    has_template = sibling_html.is_file()
    route_kind = _infer_route_kind(has_template=has_template, is_param_dir=is_param_dir)

    # Determine URL path
    if file.stem == "page":
        url_path = "/" + "/".join(url_parts) if url_parts else "/"
    else:
        parts = [*url_parts, file.stem]
        url_path = "/" + "/".join(parts)

    # Normalise trailing slash for root
    if url_path != "/":
        url_path = url_path.rstrip("/")

    # Find handler functions
    found_handlers: dict[str, Any] = {}
    for method_name in _HTTP_METHODS:
        func = getattr(module, method_name, None)
        if func is not None and callable(func):
            found_handlers[method_name.upper()] = func

    # If no HTTP-method-named functions, look for a default handler
    handler = getattr(module, "handler", None)
    if handler is not None and callable(handler) and not found_handlers:
        # Default to GET for a bare handler
        found_handlers["GET"] = handler

    # Warn about public functions that look like handler attempts
    if not found_handlers or handler is None:
        for attr_name in dir(module):
            if attr_name.startswith("_"):
                continue
            if attr_name in _HTTP_METHODS or attr_name == "handler":
                continue
            if attr_name in _HANDLER_LIKE and callable(getattr(module, attr_name, None)):
                _logger.warning(
                    "Page %s defines function %r which looks like a handler "
                    "but is not recognised. Chirp expects lowercase HTTP "
                    "method names: %s, or 'handler' as a fallback.",
                    file,
                    attr_name,
                    ", ".join(sorted(_HTTP_METHODS)),
                )
                findings.append(
                    PageHandlerFinding(
                        kind="typo",
                        file=str(file),
                        url_path=url_path,
                        function_name=attr_name,
                    )
                )

    # No handler found at all — record a missing finding so app.check() can fail fast
    # instead of the request hitting a nonexistent handler at runtime.
    if not found_handlers:
        findings.append(
            PageHandlerFinding(
                kind="missing",
                file=str(file),
                url_path=url_path,
            )
        )

    # Check for sibling template (same stem, .html extension).
    # Convention: page.py renders page.html in the same directory.
    template_name = str(sibling_html.relative_to(root)) if has_template else None

    # Derive route name: dotted path segments, with an optional module-level
    # ``name = "..."`` override. Default flows so ``url_for`` can reverse every
    # page-discovered route without per-file opt-in.
    module_name_attr = getattr(module, "name", None)
    route_name = (
        module_name_attr
        if isinstance(module_name_attr, str) and module_name_attr
        else default_route_name(url_path)
    )

    # Register each handler
    for method, func in found_handlers.items():
        route = PageRoute(
            url_path=url_path,
            handler=func,
            methods=frozenset({method}),
            layout_chain=layout_chain,
            context_providers=context_providers,
            template_name=template_name,
            name=route_name,
            meta=route_meta,
            meta_provider=meta_provider,
            actions=actions,
            viewmodel_provider=viewmodel_provider,
            kind=route_kind,
        )
        routes.append(route)
