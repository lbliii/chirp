"""Kida environment setup and app binding.

Creates a kida Environment from chirp's AppConfig and binds
user-registered filters and globals. The environment is created
once during App._freeze() and passed through the request pipeline.
"""

import warnings
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from typing import Any

from kida import ChoiceLoader, Environment, FileSystemLoader, PackageLoader

from chirp.config import AppConfig
from chirp.realtime.signal_globals import render_with_signal_finalize
from chirp.templating.filters import BUILTIN_FILTERS, BUILTIN_GLOBALS
from chirp.templating.returns import Fragment, Template
from chirp.templating.suspense import DEFERRED

# Export-only callback for the actual leaf and composed HTML, in the render context.
type _RenderCapture = Callable[
    [str, dict[str, Any], str, str, str | None, Callable[[str], str] | None], None
]
_render_capture: ContextVar[_RenderCapture | None] = ContextVar(
    "chirp_render_capture", default=None
)

#: The active app's kida ``Environment`` for the current request.
#: ``handle_request`` sets this around dispatch so middleware (which runs
#: *before* the handler and only receives ``AnyResponse``, never a Chirp
#: return type) can render a template/block to a self-contained ``Response``
#: without coupling to ``negotiate_response``. ``None`` outside a request or
#: when the app has no template environment configured.
_active_kida_env: ContextVar[Environment | None] = ContextVar("chirp_active_kida_env", default=None)


def get_active_kida_env() -> Environment | None:
    """Return the kida ``Environment`` for the active request, or ``None``.

    Set by ``handle_request`` around dispatch. Middleware uses this to render
    a template/block to HTML inside the pipeline (e.g. an HTML 429 body)
    without reaching back into the handler's negotiation path.
    """
    return _active_kida_env.get(None)


def create_environment(
    config: AppConfig,
    filters: dict[str, Callable[..., Any]],
    globals_: dict[str, Any],
    plugin_loaders: list | None = None,
) -> Environment:
    """Create a kida Environment from app configuration.

    Called once during ``App._freeze()``. The returned environment
    is immutable for the lifetime of the app.

    Supports multiple template directories via ``config.component_dirs``
    for component libraries, partials, and shared templates.
    Extra loaders (CMS, DB, state) are tried first when configured.

    Register package loaders explicitly via App.add_loader or plugin_loaders.
    """
    loaders = list(config.extra_loaders)
    loaders.append(FileSystemLoader(str(config.template_dir)))

    # Add component directories (for components, partials, shared templates)
    loaders.extend(FileSystemLoader(str(d)) for d in config.component_dirs)

    # Add chirp's built-in macros
    loaders.append(PackageLoader("chirp.templating", "macros"))

    # Add plugin template loaders (explicit integrations only)
    if plugin_loaders:
        loaders.extend(plugin_loaders)

    loader = ChoiceLoader(loaders)
    env = Environment(
        loader=loader,
        autoescape=config.autoescape,
        auto_reload=config.debug,
        trim_blocks=config.trim_blocks,
        lstrip_blocks=config.lstrip_blocks,
        strict_undefined=config.strict_undefined,
        static_context=dict(config.static_context) if config.static_context else None,
    )
    # Chirp owns CSRF via CSRFMiddleware.template_globals. Kida ships a generic
    # csrf_token() helper that warns and returns an empty hidden input when no
    # render-context token is set; remove it so ``csrf_token is defined`` means
    # Chirp CSRF middleware is actually present.
    env.globals.pop("csrf_token", None)

    # Register the ``deferred`` template test for Suspense sentinel checks.
    # Usage: ``{% if x is deferred %}`` — preferred over ``{% if x is not none %}``.
    env.add_test("deferred", lambda val: val is DEFERRED)

    # Register chirp's built-in filters (field_errors, qs, etc.)
    env.update_filters(BUILTIN_FILTERS)

    # Register user-defined filters (may override built-ins)
    if filters:
        for name, func in filters.items():
            if name in BUILTIN_FILTERS and func is not BUILTIN_FILTERS[name]:
                warnings.warn(
                    f"User filter {name!r} shadows built-in chirp filter. "
                    "This may cause unexpected template behavior.",
                    UserWarning,
                    stacklevel=2,
                )
        env.update_filters(filters)

    # Register user-defined globals
    for name, value in BUILTIN_GLOBALS.items():
        env.add_global(name, value)

    # Globals that are intentional placeholders (None-valued) meant to be
    # overridden per-request — don't warn when user code sets these.
    overridable_globals = frozenset({"shell_actions"})

    # Register user-defined globals
    for name, value in globals_.items():
        if name in BUILTIN_GLOBALS and name not in overridable_globals:
            warnings.warn(
                f"User global {name!r} shadows built-in chirp global. "
                "This may cause unexpected template behavior.",
                UserWarning,
                stacklevel=2,
            )
        env.add_global(name, value)

    return env


def register_oob_rendered_blocks(env: Environment, block_names: Iterable[str]) -> None:
    """Tell Kida that Chirp renders these OOB block names with ``render_block()``.

    K-WARN-003 flags a child ``{% block %}`` the parent chain does not define.
    Chirp layouts commonly declare OOB regions that never appear in
    ``chirp/layouts/shell.html`` because htmx swaps them by name. Registering
    those names suppresses the false warning, including when
    ``Environment(strict_warnings=True)``.

    Call once at app freeze, after every ``register_oob_region`` (and the
    built-in ``shell_actions_oob`` registration) is known. Kida's
    ``register_rendered_block`` is copy-on-write and clears the template
    cache, so a request path must not call this. Installed Kida releases
    without that method are left unchanged.
    """
    register = getattr(env, "register_rendered_block", None)
    if not callable(register):
        return
    for name in block_names:
        register(name)


def render_template(env: Environment, tpl: Template) -> str:
    """Render a full template to string."""
    template = env.get_template(tpl.template_name)
    html = render_with_signal_finalize(lambda: template.render(tpl.context))
    capture = _render_capture.get()
    if capture is not None:
        capture(tpl.template_name, tpl.context, html, html, None, None)
    return html


def render_fragment(env: Environment, frag: Fragment) -> str:
    """Render a named block from a template to string.

    Raises ``BlockNotFoundError`` (a ``KeyError`` subclass) when the named
    block does not exist in the template. Unifies the error contract across
    both OOB pipelines — region updates (PR #90) and ``OOB(...)`` return
    values both surface the same exception type with the same message shape.
    """
    template = env.get_template(frag.template_name)
    if frag.block_name not in template.list_blocks():
        from chirp.errors import BlockNotFoundError

        raise BlockNotFoundError(template=frag.template_name, block=frag.block_name)
    return render_with_signal_finalize(lambda: template.render_block(frag.block_name, frag.context))
