"""``chirp routes`` — list registered routes.

Resolves an import string to a chirp App and prints all registered
routes with method, path, QUERY media ranges, and handler info.
"""

import argparse
from typing import Any

from chirp.app.diagnostics import route_table
from chirp.cli._inspection import (
    InspectionResult,
    emit_terminal_result,
    resolution_error,
)
from chirp.cli._resolve import resolve_app


def run_routes(args: argparse.Namespace) -> None:
    """List registered routes for a chirp app.

    Resolves ``args.app`` to an App instance, discovers its route table, and
    prints a table of METHOD, PATH, QUERY MEDIA, and handler name.
    """
    emit_terminal_result(collect_routes_result(args.app))


def collect_routes_result(app_import: str) -> InspectionResult:
    """Return the registered routes as stable structured data."""
    try:
        app = resolve_app(app_import)
    except (ModuleNotFoundError, AttributeError, TypeError) as exc:
        return resolution_error(app_import, exc)

    routes = route_table(app, discover=True)
    if routes is None:
        return InspectionResult(
            {
                "ok": False,
                "error": {
                    "code": "CHIRP_ROUTER_MISSING",
                    "message": "No routes registered.",
                    "suggestion": "Register at least one route before inspecting the app.",
                    "app_import": app_import,
                },
            },
            terminal_text="No routes registered.",
            exit_code=1,
            terminal_stream="stderr",
        )

    if not routes:
        return InspectionResult(
            {"app_import": app_import, "routes": []},
            terminal_text="No routes registered.",
        )

    rows: list[dict[str, Any]] = []
    for route in routes:
        methods = sorted(route.methods)
        handler_name = getattr(route.handler, "__name__", str(route.handler))
        if route.name:
            handler_name = f"{handler_name} ({route.name})"
        rows.append(
            {
                "methods": methods,
                "path": route.path,
                "handler": handler_name,
                "name": route.name,
                "query_media_types": list(route.query_media_types or ()),
            }
        )

    return InspectionResult(
        {"app_import": app_import, "routes": rows},
        terminal_text=_format_route_table(rows),
    )


def _format_route_table(rows: list[dict[str, Any]]) -> str:
    """Format structured route rows using the established CLI table."""
    terminal_rows = [
        (
            ", ".join(row["methods"]),
            str(row["path"]),
            ", ".join(row["query_media_types"]) or "-",
            str(row["handler"]),
        )
        for row in rows
    ]

    # Column widths
    max_methods = max(len(r[0]) for r in terminal_rows)
    max_path = max(len(r[1]) for r in terminal_rows)
    max_methods = max(max_methods, 6)  # "METHOD" header
    max_path = max(max_path, 4)  # "PATH" header
    max_query_media = max(max(len(r[2]) for r in terminal_rows), len("QUERY MEDIA"))

    # Print table
    fmt = f"{{:<{max_methods}}}  {{:<{max_path}}}  {{:<{max_query_media}}}  {{}}"
    lines = [fmt.format("METHOD", "PATH", "QUERY MEDIA", "HANDLER")]
    sep_len = (
        max_methods
        + max_path
        + max_query_media
        + 6
        + max((len(r[3]) for r in terminal_rows), default=0)
    )
    lines.append("-" * min(sep_len, 80))
    lines.extend(
        fmt.format(methods, path, query_media, handler)
        for methods, path, query_media, handler in terminal_rows
    )
    return "\n".join(lines)
