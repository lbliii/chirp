"""Context cascade for filesystem-based page routes.

Runs ``_context.py`` providers from root to deepest, merging results.
Child context overrides parent — like Bengal's cascade_snapshot but
for live server requests instead of static site builds.
"""

import inspect
from typing import TYPE_CHECKING, Any

from chirp.pages.shell_actions import (
    SHELL_ACTIONS_CONTEXT_KEY,
    merge_shell_actions,
    normalize_shell_actions,
)
from chirp.pages.types import ContextProvider

if TYPE_CHECKING:
    from chirp.http.request import Request


async def build_cascade_context(
    providers: tuple[ContextProvider, ...],
    path_params: dict[str, str],
    service_providers: dict[type, Any] | None = None,
    *,
    request: Request | None = None,
) -> dict[str, Any]:
    """Run context providers from root to leaf, merging results.

    Each provider's output is merged into the accumulated context.
    Later providers (deeper in the filesystem) override earlier ones.

    Providers may raise ``HTTPError`` subclasses (e.g. ``NotFound``)
    to abort the cascade early.  The exception propagates to the
    caller (``page_wrapper``), which is wrapped by ``handle_request``
    — chirp's standard error pipeline renders the appropriate error
    page automatically.  This eliminates the need for downstream
    handlers to guard against missing resources::

        # In _context.py:
        from chirp import NotFound

        def context(doc_id: str) -> dict:
            doc = store.get(doc_id)
            if doc is None:
                raise NotFound(f"Document {doc_id} not found")
            return {"doc": doc}

    Args:
        providers: Context providers ordered from root (depth=0) to leaf.
        path_params: Extracted path parameters from the URL match.
        service_providers: Type-keyed factories from ``app.provide()``.
            Provider params with matching annotations are resolved from these.

    Returns:
        Merged context dictionary.

    Raises:
        HTTPError: If a provider raises (e.g. ``NotFound``).
    """
    ctx: dict[str, Any] = {}
    svc = service_providers or {}
    for provider in providers:
        result = _call_provider(provider.func, path_params, ctx, svc, request=request)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, dict):
            for key, value in result.items():
                if key != SHELL_ACTIONS_CONTEXT_KEY:
                    ctx[key] = value
                    continue

                current = normalize_shell_actions(ctx.get(SHELL_ACTIONS_CONTEXT_KEY))
                incoming = normalize_shell_actions(value)
                merged = merge_shell_actions(current, incoming)
                if merged is not None:
                    ctx[SHELL_ACTIONS_CONTEXT_KEY] = merged
    return ctx


def _call_provider(
    func: Any,
    path_params: dict[str, str],
    accumulated_ctx: dict[str, Any],
    service_providers: dict[type, Any],
    *,
    request: Request | None = None,
) -> Any:
    """Call a context provider, injecting path params, parent context, and services.

    The provider function's signature determines which arguments it receives:
    - ``request`` (by name or ``Request`` annotation) comes from the active request.
    - Path params (e.g. ``name`` from ``/skill/{name}``) come from the URL.
    - Other params come from the accumulated context of parent providers.
    - Params with type annotations matching ``app.provide()`` are resolved
      from service providers::

        def context() -> dict:
            ...  # receives nothing

        def context(request: Request) -> dict:
            ...  # current_path from request.path

        def context(doc_id: str, store: DocumentStore) -> dict:
            ...  # doc_id from path, store from app.provide()
    """
    from chirp.http.request import Request as RequestType
    from chirp.pages.resolve import eval_signature

    sig = eval_signature(func)
    kwargs: dict[str, Any] = {}

    for name, param in sig.parameters.items():
        if request is not None and (name == "request" or param.annotation is RequestType):
            kwargs[name] = request
        elif name in path_params:
            value = path_params[name]
            if param.annotation is not inspect.Parameter.empty:
                try:
                    kwargs[name] = param.annotation(value)
                except ValueError, TypeError:
                    from chirp.errors import NotFound

                    raise NotFound(
                        f"Path parameter '{name}' expected "
                        f"{param.annotation.__name__}, got '{value}'."
                    ) from None
            else:
                kwargs[name] = value
        elif name in accumulated_ctx:
            kwargs[name] = accumulated_ctx[name]
        elif (
            param.annotation is not inspect.Parameter.empty
            and param.annotation in service_providers
        ):
            kwargs[name] = service_providers[param.annotation]()

    return func(**kwargs)
