"""Compiled router with trie-based path matching.

Routes are registered during setup and compiled into an immutable
lookup structure when the app freezes.
"""

import keyword
import re
from dataclasses import dataclass

from chirp.errors import ConfigurationError, MethodNotAllowed, NotFound
from chirp.routing.params import CONVERTERS
from chirp.routing.route import PathSegment, Route, RouteMatch

_PARAM_TYPE_PRIORITY = {
    "int": 0,
    "float": 1,
    "str": 2,
}


def _route_path_has_flask_syntax(path: str) -> bool:
    """Return True if path uses ``<param>`` instead of ``{param}``."""
    for part in path.strip("/").split("/"):
        if not part:
            continue
        if part.startswith("<") and part.endswith(">"):
            return True
    return False


def validate_route_path(path: str) -> None:
    """Raise if path uses invalid ``<param>`` syntax. Chirp expects ``{param}``."""
    if _route_path_has_flask_syntax(path):
        raise ConfigurationError(
            f"Route path uses '<param>' but Chirp expects '{{param}}'. "
            f"Got: {path!r}. See docs/routing/routes.md"
        )


def parse_path(path: str) -> list[PathSegment]:
    """Parse a route path string into segments.

    Examples::

        "/users"          -> [PathSegment("users")]
        "/users/{id}"     -> [PathSegment("users"), PathSegment("{id}", is_param=True, ...)]
        "/users/{id:int}" -> [PathSegment("{id:int}", is_param=True, param_type="int")]
        "/files/{path:path}" -> [PathSegment("{path:path}", is_param=True, param_type="path")]
    """
    validate_route_path(path)
    segments: list[PathSegment] = []
    parts = [part for part in path.strip("/").split("/") if part]
    for index, part in enumerate(parts):
        if not part:
            continue
        if part.startswith("{") and part.endswith("}"):
            inner = part[1:-1]
            if ":" in inner:
                param_name, param_type = inner.split(":", 1)
            else:
                param_name = inner
                param_type = "str"
            if not param_name:
                raise ConfigurationError(f"Path parameter name cannot be empty. Route: {path!r}")
            if not param_name.isidentifier():
                suggestion = param_name.replace("-", "_")
                hint = (
                    f" Use '{{{suggestion}}}' instead."
                    if suggestion.isidentifier() and not keyword.iskeyword(suggestion)
                    else ""
                )
                raise ConfigurationError(
                    f"Path parameter '{{{param_name}}}' is not a valid Python "
                    f"identifier.{hint} Route: {path!r}"
                )
            if keyword.iskeyword(param_name):
                raise ConfigurationError(
                    f"Path parameter '{{{param_name}}}' is a Python keyword "
                    f"and cannot be used as a parameter name. "
                    f"Route: {path!r}"
                )
            if param_type not in CONVERTERS:
                allowed = ", ".join(sorted(CONVERTERS))
                raise ConfigurationError(
                    f"Unknown path parameter converter '{param_type}' in route "
                    f"{path!r}. Supported converters: {allowed}."
                )
            if param_type == "path" and index != len(parts) - 1:
                raise ConfigurationError(
                    f"Path converter '{{{param_name}:path}}' must be the final "
                    f"segment in route {path!r}."
                )
            segments.append(
                PathSegment(
                    value=part,
                    is_param=True,
                    param_name=param_name,
                    param_type=param_type,
                )
            )
        else:
            if "{" in part or "}" in part:
                raise ConfigurationError(
                    f"Malformed path parameter segment {part!r} in route {path!r}. "
                    "Use '{name}' or '{name:type}'."
                )
            segments.append(PathSegment(value=part))
    return segments


class _TrieNode:
    """A node in the route trie. Mutable during compilation only."""

    __slots__ = ("catch_all_route", "children", "param_edges", "routes_by_method")

    def __init__(self) -> None:
        # Static segment children: "users" -> node
        self.children: dict[str, _TrieNode] = {}
        # Parameter children. Multiple typed/name variants can share a level.
        self.param_edges: list[_ParamEdge] = []
        # Catch-all route (path converter)
        self.catch_all_route: _CatchAllEdge | None = None
        # Routes at this node, keyed by HTTP method
        self.routes_by_method: dict[str, Route] = {}


@dataclass(slots=True)
class _ParamEdge:
    """A parameter edge in the trie."""

    param_name: str
    param_type: str
    regex: re.Pattern[str]
    node: _TrieNode


@dataclass(slots=True)
class _CatchAllEdge:
    """A catch-all (path) edge — consumes remaining path."""

    param_name: str
    route_by_method: dict[str, Route]


@dataclass(frozen=True, slots=True)
class _PathDiscovery:
    """Immutable path-scoped method metadata for protocol discovery."""

    allowed_methods: frozenset[str]
    query_media_types: tuple[str, ...] | None
    explicit_options: bool


class Router:
    """Compiled router with trie-based path matching.

    Usage::

        router = Router()
        router.add(Route("/users", handler, frozenset({"GET"})))
        router.add(Route("/users/{id:int}", handler, frozenset({"GET"})))
        router.compile()
        match = router.match("GET", "/users/42")
    """

    __slots__ = ("_root", "_route_shapes", "_route_table")

    def __init__(self) -> None:
        self._root = _TrieNode()
        self._route_shapes: dict[tuple[tuple[str, str], ...], dict[str, Route]] = {}
        self._route_table: tuple[Route, ...] | None = None

    def add(self, route: Route) -> None:
        """Add a route to the router. Must be called before compile()."""
        if self._route_table is not None:
            msg = "Cannot add routes after compilation."
            raise RuntimeError(msg)

        segments = parse_path(route.path)
        self._register_shape(route, segments)
        node = self._root

        for seg in segments:
            if seg.is_param and seg.param_type == "path":
                # Catch-all: consumes rest of path, must be last segment
                if node.catch_all_route is None:
                    node.catch_all_route = _CatchAllEdge(
                        param_name=seg.param_name or "path",
                        route_by_method={},
                    )
                for method in route.methods:
                    node.catch_all_route.route_by_method[method] = route
                return

            if seg.is_param:
                # Parameter segment
                edge = self._get_or_create_param_edge(node, seg)
                node = edge.node
            else:
                # Static segment
                if seg.value not in node.children:
                    node.children[seg.value] = _TrieNode()
                node = node.children[seg.value]

        # Register methods at the terminal node
        for method in route.methods:
            existing = node.routes_by_method.get(method)
            if existing is not None:
                msg = (
                    f"Duplicate route: {method} {route.path} is already "
                    f"registered to {existing.handler!r}. "
                    f"Cannot also register {route.handler!r}."
                )
                raise ConfigurationError(msg)
            node.routes_by_method[method] = route

    def _register_shape(self, route: Route, segments: list[PathSegment]) -> None:
        """Reject duplicate path shapes that differ only by parameter names."""
        shape = tuple(
            ("param", segment.param_type) if segment.is_param else ("static", segment.value)
            for segment in segments
        )
        routes_by_method = self._route_shapes.setdefault(shape, {})
        for method in route.methods:
            existing = routes_by_method.get(method)
            if existing is not None:
                msg = (
                    f"Duplicate route shape: {method} {route.path} conflicts "
                    f"with already registered route {existing.path}. "
                    "Parameter names do not disambiguate routes."
                )
                raise ConfigurationError(msg)
            routes_by_method[method] = route

    def _get_or_create_param_edge(self, node: _TrieNode, segment: PathSegment) -> _ParamEdge:
        param_name = segment.param_name or ""
        param_type = segment.param_type
        for edge in node.param_edges:
            if edge.param_name == param_name and edge.param_type == param_type:
                return edge

        pattern, _ = CONVERTERS[param_type]
        edge = _ParamEdge(
            param_name=param_name,
            param_type=param_type,
            regex=re.compile(f"^{pattern}$"),
            node=_TrieNode(),
        )
        node.param_edges.append(edge)
        node.param_edges.sort(key=lambda item: _PARAM_TYPE_PRIORITY.get(item.param_type, 100))
        return edge

    @property
    def routes(self) -> list[Route]:
        """Return a caller-owned list of the registered routes."""
        return list(self.route_table)

    @property
    def route_table(self) -> tuple[Route, ...]:
        """Read-only routes in trie traversal order, shared once compiled."""
        if self._route_table is not None:
            return self._route_table
        result: list[Route] = []
        self._collect_routes(self._root, set(), result)
        return tuple(result)

    def _collect_routes(
        self,
        node: _TrieNode,
        seen: set[int],
        result: list[Route],
    ) -> None:
        """Recursively collect routes from the trie."""
        for route in node.routes_by_method.values():
            route_id = id(route)
            if route_id not in seen:
                seen.add(route_id)
                result.append(route)

        for child in node.children.values():
            self._collect_routes(child, seen, result)

        for edge in node.param_edges:
            self._collect_routes(edge.node, seen, result)

        if node.catch_all_route is not None:
            for route in node.catch_all_route.route_by_method.values():
                route_id = id(route)
                if route_id not in seen:
                    seen.add(route_id)
                    result.append(route)

    def compile(self) -> None:
        """Freeze the router. No more routes can be added."""
        self._route_table = self.route_table

    def match(self, method: str, path: str) -> RouteMatch:
        """Match a request path and method against compiled routes.

        An explicitly registered ``HEAD`` route wins. Otherwise ``HEAD``
        selects the matching ``GET`` route, while the request itself retains
        its original method for handler and middleware inspection.

        Returns a ``RouteMatch`` on success.
        Raises ``NotFound`` if no route matches the path.
        Raises ``MethodNotAllowed`` if the path matches but the method doesn't.
        """
        parts = [p for p in path.strip("/").split("/") if p]
        result = self._match_node(self._root, parts, 0, {})

        if result is None:
            raise NotFound(f"No route matches {method} {path!r}")

        node, params = result

        # Check for catch-all at this node (if we consumed all parts)
        if method in node.routes_by_method:
            return RouteMatch(route=node.routes_by_method[method], path_params=params)
        if method == "HEAD" and "GET" in node.routes_by_method:
            return RouteMatch(route=node.routes_by_method["GET"], path_params=params)

        # Method not allowed?
        if node.routes_by_method:
            all_methods = self._effective_methods(node.routes_by_method)
            allow_value = ", ".join(sorted(all_methods))
            raise MethodNotAllowed(
                all_methods,
                detail=(
                    f"Method {method} is not allowed for route {path!r}. "
                    f"Allowed methods: {allow_value}."
                ),
            )

        raise NotFound(f"No route matches {method} {path!r}")

    @staticmethod
    def _effective_methods(routes_by_method: dict[str, Route]) -> frozenset[str]:
        methods = set(routes_by_method)
        if "GET" in methods:
            methods.add("HEAD")
        query_route = routes_by_method.get("QUERY")
        if query_route is not None and query_route.query_media_types:
            methods.add("OPTIONS")
        return frozenset(methods)

    def _discover_path(self, path: str) -> _PathDiscovery | None:
        """Return method and QUERY metadata for a matched path, ignoring method."""
        parts = [part for part in path.strip("/").split("/") if part]
        result = self._match_node(self._root, parts, 0, {})
        if result is None:
            return None
        node, _ = result
        query_route = node.routes_by_method.get("QUERY")
        return _PathDiscovery(
            allowed_methods=self._effective_methods(node.routes_by_method),
            query_media_types=(query_route.query_media_types if query_route is not None else None),
            explicit_options="OPTIONS" in node.routes_by_method,
        )

    def _match_node(
        self,
        node: _TrieNode,
        parts: list[str],
        index: int,
        params: dict[str, str],
    ) -> tuple[_TrieNode, dict[str, str]] | None:
        """Recursively match path parts against the trie."""
        # All parts consumed — return this node
        if index == len(parts):
            if node.routes_by_method:
                return node, params
            return None

        part = parts[index]

        # 1. Try static child first (exact match)
        if part in node.children:
            result = self._match_node(node.children[part], parts, index + 1, params)
            if result is not None:
                return result

        # 2. Try parameter children in specificity order
        for edge in node.param_edges:
            if edge.regex.match(part):
                new_params = {**params, edge.param_name: part}
                result = self._match_node(edge.node, parts, index + 1, new_params)
                if result is not None:
                    return result

        # 3. Try catch-all
        if node.catch_all_route is not None:
            remaining = "/".join(parts[index:])
            new_params = {**params, node.catch_all_route.param_name: remaining}
            # Create a synthetic node with the catch-all routes
            synthetic = _TrieNode()
            synthetic.routes_by_method = node.catch_all_route.route_by_method
            return synthetic, new_params

        return None
