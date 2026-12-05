"""Live-block contract checks.

Validates each ``@app.live_block(route, block)`` declaration:

- ``live_block_unreachable_route`` — the declared route is not registered.
- ``live_block_unknown`` — the route's template has no block with that name.

Filesystem routes use their mapped template. For an imperative route, the
checker looks for a literal template name in the live-block handler's source.
Route existence can be checked even when the template is unknown.
"""

from __future__ import annotations

import inspect
import re
from typing import TYPE_CHECKING

from .types import ContractIssue, Severity

if TYPE_CHECKING:
    from kida import Environment

    from chirp.live_blocks import LiveBlockSpec
    from chirp.routing.router import Router


_TEMPLATE_CALL_PATTERN = re.compile(
    r'(?:Template|Fragment|Page|Suspense|LayoutPage)\s*\(\s*["\']([^"\']+\.html)["\']'
)


def _resolve_template_for_route(
    spec: LiveBlockSpec,
    route_templates: dict[str, str],
) -> str | None:
    template = route_templates.get(spec.route)
    if template:
        return template
    try:
        src = inspect.getsource(spec.handler)
    except TypeError, OSError:
        return None
    match = _TEMPLATE_CALL_PATTERN.search(src)
    return match.group(1) if match else None


def check_live_blocks(
    live_blocks: tuple[LiveBlockSpec, ...],
    router: Router,
    route_templates: dict[str, str],
    kida_env: Environment | None,
) -> list[ContractIssue]:
    """Validate live-block declarations against routes and templates."""
    issues: list[ContractIssue] = []
    if not live_blocks:
        return issues

    registered_paths = {route.path for route in router.route_table}

    for spec in live_blocks:
        route, block = spec.route, spec.block
        if route not in registered_paths:
            issues.append(
                ContractIssue(
                    severity=Severity.ERROR,
                    category="live_block_unreachable_route",
                    message=(
                        f"@app.live_block('{route}', '{block}') targets route "
                        f"'{route}' but no such route is registered."
                    ),
                    route=route,
                )
            )
            continue

        if kida_env is None:
            continue

        template = _resolve_template_for_route(spec, route_templates)
        if template is None:
            continue

        try:
            tmpl = kida_env.get_template(template)
            blocks = tmpl.block_metadata()
        except Exception:
            issues.append(
                ContractIssue(
                    severity=Severity.ERROR,
                    category="live_block_unknown",
                    message=(
                        f"@app.live_block('{route}', '{block}') references template "
                        f"'{template}' which could not be loaded."
                    ),
                    route=route,
                    template=template,
                )
            )
            continue

        if block not in blocks:
            issues.append(
                ContractIssue(
                    severity=Severity.ERROR,
                    category="live_block_unknown",
                    message=(
                        f"@app.live_block('{route}', '{block}') declares block "
                        f"'{block}' but template '{template}' has no such block. "
                        f"Available: {', '.join(sorted(blocks)) or '(none)'}."
                    ),
                    route=route,
                    template=template,
                )
            )
    return issues
