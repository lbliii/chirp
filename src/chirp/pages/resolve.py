"""Page handler argument resolution and result upgrade.

Extracts the parameter-resolution and Page-to-LayoutPage logic from
the ``page_wrapper`` closure in ``App._register_page_handler`` into
standalone, testable functions.

Resolution priority for each handler parameter:

1. ``request`` — the Request object (by name or annotation)
2. Path parameters — from the URL match, with type coercion
3. Cascade context — from ``_context.py`` providers
4. Service providers — registered via ``app.provide()``
5. Extractable dataclasses — from query (GET) or body (POST)
"""

import inspect
import warnings
from collections.abc import Callable
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from chirp.extraction import is_extractable_dataclass
from chirp.pages.shell_actions import (
    SHELL_ACTIONS_CONTEXT_KEY,
    merge_shell_actions,
    normalize_shell_actions,
)


@lru_cache(maxsize=512)
def _cached_eval_sig(func: Callable[..., Any]) -> inspect.Signature:
    """Cache evaluated signature per callable (thread-safe).

    ``functools.lru_cache`` is thread-safe, including on free-threaded CPython.
    The cache key is the callable object itself, so a hot-reloaded function is
    a new entry. ``id()`` is not used: recycled ids after GC would otherwise
    return a stale signature.
    """
    return inspect.signature(func, eval_str=True)


def eval_signature(func: Callable[..., Any]) -> inspect.Signature:
    """Return the evaluated signature for *func*, caching hashable callables."""
    try:
        hash(func)
    except TypeError:
        return inspect.signature(func, eval_str=True)
    return _cached_eval_sig(func)


def _invoke_provider_factory(
    factory: Callable[..., Any],
    request: object,
    cascade_ctx: dict[str, Any],
) -> Any:
    """Call a service provider factory, injecting request/cascade_ctx if requested."""
    from chirp.http.request import Request as RequestType

    sig = eval_signature(factory)
    kwargs: dict[str, Any] = {}
    for pname, p in sig.parameters.items():
        if pname == "request" or p.annotation is RequestType:
            kwargs[pname] = request
        elif pname in ("cascade_ctx", "context"):
            kwargs[pname] = cascade_ctx
    return factory(**kwargs)


if TYPE_CHECKING:
    from chirp.http.request import Request
    from chirp.pages.types import ContextProvider, LayoutChain


def _warn_if_page_root_missing(result: Any) -> None:
    """Warn when Page lacks page_block_name — boosted nav uses block_name as page root."""
    from chirp.templating.returns import Page

    if not isinstance(result, Page):
        return
    if result.page_block_name is not None:
        return
    warnings.warn(
        f"Page({result.template_name!r}, {result.block_name!r}) has no page_block_name — "
        "boosted navigation will use the fragment block as the page root. "
        "Set page_block_name='page_root' (or another fragment-safe block) "
        "if the fragment block is narrower than the intended page view.",
        UserWarning,
        stacklevel=3,
    )


def _handler_signature_info(
    handler: Callable[..., Any],
) -> tuple[inspect.Signature, bool]:
    """Evaluate a handler signature and whether it expects a dataclass body."""
    sig = eval_signature(handler)
    needs_body = any(
        p.annotation is not inspect.Parameter.empty and is_extractable_dataclass(p.annotation)
        for p in sig.parameters.values()
    )
    return sig, needs_body


@lru_cache(maxsize=512)
def _cached_handler_sig(handler: Callable[..., Any]) -> tuple[inspect.Signature, bool]:
    """Cache evaluated handler signature and dataclass-body flag per handler.

    ``functools.lru_cache`` is thread-safe, including on free-threaded CPython.
    The cache key is the handler object itself, so a hot-reloaded function is a
    new entry and cannot reuse a stale signature.
    """
    return _handler_signature_info(handler)


def _handler_sig(handler: Callable[..., Any]) -> tuple[inspect.Signature, bool]:
    """Return the cached signature when *handler* is hashable."""
    try:
        hash(handler)
    except TypeError:
        return _handler_signature_info(handler)
    return _cached_handler_sig(handler)


async def resolve_kwargs(
    handler: Callable[..., Any],
    request: Request,
    cascade_ctx: dict[str, Any],
    service_providers: dict[type, Callable[..., Any]],
) -> dict[str, Any]:
    """Build keyword arguments for a page handler from request context.

    Inspects *handler*'s signature and resolves each parameter from the
    available sources in priority order.  For non-GET methods, pre-reads
    the request body when the handler expects an extractable dataclass.

    Args:
        handler: The user-defined page handler function.
        request: The current HTTP request.
        cascade_ctx: Merged context from ``_context.py`` providers.
        service_providers: Type-keyed factories from ``app.provide()``.

    Returns:
        A dict of keyword arguments ready to pass to *handler*.
    """
    from chirp._internal.kwargs_resolve import build_base_kwargs

    sig, needs_body = _handler_sig(handler)

    body_data: dict[str, Any] | None = None
    if request.method not in ("GET", "HEAD") and needs_body:
        ct = request.content_type or ""
        if "json" in ct:
            body_data = await request.json()
        else:
            body_data = dict(await request.form())

    return build_base_kwargs(
        sig,
        request,
        request.path_params,
        body_data,
        cascade_ctx=cascade_ctx,
        providers=service_providers,
        invoke_provider=_invoke_provider_factory,
    )


def upgrade_result(
    result: Any,
    cascade_ctx: dict[str, Any],
    layout_chain: LayoutChain | None,
    context_providers: tuple[ContextProvider, ...],
    request: Request | None = None,
    template_name: str | None = None,
) -> Any:
    """Upgrade a Page result to a LayoutPage with layout chain metadata.

    If *result* is a ``Page``, merges cascade context with the page's
    own context and wraps it in a ``LayoutPage`` for layout composition.
    If *result* is a ``Suspense`` and *layout_chain* has layouts, wraps
    it in a ``LayoutSuspense`` so the shell is composed with layouts.
    All other return types pass through unchanged.

    Args:
        result: The handler's return value.
        cascade_ctx: Merged context from ``_context.py`` providers.
        layout_chain: The layout chain for this page route.
        context_providers: The context providers for this page route.
        request: The current request (for LayoutSuspense fragment detection).

    Returns:
        A ``LayoutPage`` if *result* was a ``Page``, a ``LayoutSuspense``
        if *result* was a ``Suspense`` with layouts, otherwise *result*
        unchanged.
    """
    from chirp.templating.composition import PageComposition
    from chirp.templating.returns import OOB, LayoutPage, LayoutSuspense, Page, Suspense

    merged_ctx = _merge_result_context(cascade_ctx, getattr(result, "context", {}))

    if isinstance(result, Page):
        _warn_if_page_root_missing(result)
        return LayoutPage(
            result.template_name,
            result.block_name,
            page_block_name=result.page_block_name,
            layout_chain=layout_chain,
            context_providers=context_providers,
            **merged_ctx,
        )

    if (
        isinstance(result, Suspense)
        and layout_chain is not None
        and getattr(layout_chain, "layouts", ())
    ):
        layout_ctx = {k: (None if inspect.isawaitable(v) else v) for k, v in merged_ctx.items()}
        return LayoutSuspense(
            result,
            layout_chain,
            context=layout_ctx,
            request=request,
        )

    if isinstance(result, OOB):
        upgraded_main = upgrade_result(
            result.main,
            cascade_ctx,
            layout_chain,
            context_providers,
            request=request,
            template_name=template_name,
        )
        if upgraded_main is result.main:
            return result
        return OOB(upgraded_main, *result.oob_fragments)

    if isinstance(result, PageComposition):
        needs_chain = result.layout_chain is None and layout_chain is not None
        needs_providers = not result.context_providers and context_providers
        if needs_chain or needs_providers:
            merged_ctx = _merge_result_context(cascade_ctx, result.context)
            return PageComposition(
                template=result.template,
                fragment_block=result.fragment_block,
                page_block=result.page_block,
                context=merged_ctx,
                regions=result.regions,
                layout_chain=layout_chain if needs_chain else result.layout_chain,
                context_providers=context_providers
                if needs_providers
                else result.context_providers,
            )
        return result

    if isinstance(result, dict) and template_name is not None:
        merged_ctx = _merge_result_context(cascade_ctx, result)
        return PageComposition(
            template=template_name,
            context=merged_ctx,
            layout_chain=layout_chain,
            context_providers=context_providers,
        )

    return result


def _merge_result_context(
    cascade_ctx: dict[str, Any], result_ctx: dict[str, Any]
) -> dict[str, Any]:
    """Merge page result context with cascade context, preserving shell semantics."""
    merged_ctx = {**cascade_ctx, **result_ctx}
    cascade_actions = normalize_shell_actions(cascade_ctx.get(SHELL_ACTIONS_CONTEXT_KEY))
    result_actions = normalize_shell_actions(result_ctx.get(SHELL_ACTIONS_CONTEXT_KEY))
    merged_actions = merge_shell_actions(cascade_actions, result_actions)
    if merged_actions is not None:
        merged_ctx[SHELL_ACTIONS_CONTEXT_KEY] = merged_actions
    return merged_ctx
