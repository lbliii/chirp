"""App-owned lookups used by template integrations."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from chirp.app import App


def registered_template_global(app: App, name: str) -> Any:
    """Read a setup registration without creating a template environment."""
    return app._mutable_state.template_globals.get(name)


def published_swap_attrs(app: App, href: str, *, hx_boost: bool = True) -> dict[str, str]:
    """Resolve a link with the built-in helper once freeze has finished."""
    runtime = app._runtime_state
    if not runtime.frozen or runtime.builtin_swap_attrs is None:
        return {}
    return runtime.builtin_swap_attrs(href, hx_boost=hx_boost)
