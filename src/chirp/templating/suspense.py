"""Suspense-style streaming — shell first, deferred blocks via OOB.

Renders a page shell immediately with skeleton/fallback content for
blocks whose data is still loading, then streams in the real content
as each async source resolves.

Two delivery strategies (auto-selected by the negotiation layer):

- **htmx navigations**: deferred blocks arrive as ``hx-swap-oob``
  elements that htmx processes automatically.
- **Initial page loads**: ``<template>`` + inline ``<script>`` pairs
  swap content into place without any framework dependency.

Pipeline::

    Suspense("dashboard.html",
        header=site_header(),    # sync — available in the shell
        stats=load_stats(),      # awaitable — deferred
        feed=load_feed(),        # awaitable — deferred
    )

    1. Separate sync vs. awaitable context values
    2. Render shell with sync context + ``DEFERRED`` sentinel for awaitable
       keys + the ``__chirp_defer_pending__`` frozenset (``CHIRP_DEFER_PENDING_KEY``)
    3. Yield shell as first chunk (instant first paint)
    4. Resolve awaitables concurrently
    5. Determine blocks to re-render:
       a. If ``defer_blocks`` is set, use that list directly
       b. Otherwise, discover via ``block_metadata().depends_on``
          and prune ancestor blocks (strict ``depends_on`` superset)
    6. Render each block once its dependencies resolve
    7. Yield OOB swap chunks (htmx or <template>+<script>)
"""

import asyncio
import contextvars
import inspect
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import anyio
import anyio.to_thread
from kida import Environment

from chirp.realtime.signal_globals import reset_referenced, restore_referenced
from chirp.templating.analysis import rendered_blocks
from chirp.templating.oob_registry import OOBRegistry
from chirp.templating.returns import Suspense

logger = logging.getLogger("chirp.suspense")

if TYPE_CHECKING:
    from kida import Template
    from kida.nodes import Node

    from chirp.templating.fragment_target_registry import FragmentTargetRegistry

type DeferEdgeKind = Literal["feeds", "couples"]


@dataclass(frozen=True, slots=True)
class DeferEdge:
    """One edge in a Suspense defer execution DAG.

    ``feeds`` links a deferred context key to a leaf block discovered via
    ``depends_on``. ``couples`` links two deferred keys that share a leaf block
    (they are not independent for concurrent checkout / contract purposes).
    """

    kind: DeferEdgeKind
    source: str
    destination: str


@dataclass(frozen=True, slots=True)
class DeferExecutionPlan:
    """Internal Suspense defer plan — discovery + ancestor pruning.

    Not a public return type. Used by runtime ``render_suspense`` and by
    ``AppCompiler``'s freeze-time Suspense DAG (#948).
    """

    template_name: str
    deferred_keys: tuple[str, ...]
    blocks: tuple[str, ...]
    key_to_blocks: tuple[tuple[str, tuple[str, ...]], ...]
    pruned_ancestors: tuple[str, ...]
    edges: tuple[DeferEdge, ...]
    explicit_blocks: bool = False

    @property
    def key_blocks(self) -> Mapping[str, tuple[str, ...]]:
        return dict(self.key_to_blocks)

    def independent_keys(self) -> frozenset[str]:
        """Deferred keys that do not share a leaf block with any other key."""
        coupled: set[str] = set()
        for edge in self.edges:
            if edge.kind == "couples":
                coupled.add(edge.source)
                coupled.add(edge.destination)
        return frozenset(self.deferred_keys) - coupled

    def coupled_key_pairs(self) -> frozenset[tuple[str, str]]:
        """Unordered pairs of deferred keys that share at least one leaf block."""
        return frozenset(
            (min(edge.source, edge.destination), max(edge.source, edge.destination))
            for edge in self.edges
            if edge.kind == "couples"
        )


#: Shell / deferred-block template context key for which context keys are
#: still awaiting resolution.  Shell render: ``frozenset`` of deferred names;
#: sync-only renders and deferred block re-renders: empty ``frozenset``.
#: Do not pass a user context key with this name — it is reserved.
CHIRP_DEFER_PENDING_KEY = "__chirp_defer_pending__"


class _Deferred:
    """Sentinel value for Suspense deferred context keys.

    Used instead of ``None`` so that templates can distinguish "not yet loaded"
    from "loaded but empty/falsy".  The ``deferred`` kida test
    (``{% if x is deferred %}``) checks identity against this singleton.

    ``__bool__`` raises ``TypeError`` so that bare ``{% if x %}`` fails loudly
    instead of silently treating a pending value as falsy.
    """

    _instance: _Deferred | None = None

    def __new__(cls) -> _Deferred:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        raise TypeError(
            "Deferred value used in a boolean context. "
            "Use '{% if x is deferred %}' instead of '{% if x %}' — "
            "bare truthiness checks are ambiguous for deferred values."
        )

    def __repr__(self) -> str:
        return "<DEFERRED>"


#: Singleton sentinel for deferred Suspense context values.
#: Use ``{% if x is deferred %}`` in templates to check for this value.
DEFERRED = _Deferred()


# ---------------------------------------------------------------------------
# OOB formatters
# ---------------------------------------------------------------------------


def format_oob_htmx(
    block_html: str,
    target_id: str,
    swap: str = "true",
    *,
    wrap: bool = True,
) -> str:
    """Wrap rendered block HTML as an htmx OOB swap element.

    htmx scans the response body for elements with ``hx-swap-oob``
    and swaps them into the page by ``id``.
    """
    if not wrap:
        return block_html
    return f'<div id="{target_id}" hx-swap-oob="{swap}">{block_html}</div>'


def format_oob_script(block_html: str, target_id: str, *, nonce: str = "") -> str:
    """Wrap rendered block HTML as a ``<template>`` + ``<script>`` pair.

    Used for initial page loads where htmx OOB is not available.
    The inline script moves template content into the target element.

    If the block's first child element has the same ``id`` as the target,
    ``replaceWith`` is used (outerHTML-style) to avoid double-nesting.
    Otherwise ``innerHTML`` replacement is used.

    When *nonce* is non-empty, the emitted ``<script>`` carries a
    ``nonce="..."`` attribute so it survives a nonce-based CSP that no longer
    ships ``'unsafe-inline'``. Suspense streams capture the live request nonce
    (see :func:`chirp.middleware.csp_nonce.csp_nonce`) at this call site.
    """
    escaped_id = target_id.replace('"', "&quot;")
    template_id = f"_chirp_d_{target_id}"
    nonce_attr = f' nonce="{nonce}"' if nonce else ""
    return (
        f'<template id="{template_id}">{block_html}</template>'
        f"<script{nonce_attr}>"
        f'(function(){{var t=document.getElementById("{template_id}"),'
        f'e=document.getElementById("{escaped_id}");'
        f"if(t&&e){{var c=t.content.cloneNode(true);"
        f"var f=c.firstElementChild;"
        f'if(f&&f.id==="{escaped_id}"){{e.replaceWith(c);}}'
        f"else{{e.innerHTML='';e.appendChild(c);}}"
        f"t.remove();}}}})();"
        f"</script>"
    )


# ---------------------------------------------------------------------------
# Error fallback rendering
# ---------------------------------------------------------------------------

_DEFAULT_ERROR_HTML = (
    '<div class="chirp-suspense-error" data-block="{block_name}">Error loading {block_name}</div>'
)


async def _render_error_html(
    env: Environment,
    *,
    block_name: str,
    deferred_key: str,
    error: BaseException | None,
    error_template: str | None,
    error_block: str,
    suspense_error_block: str | None,
) -> str:
    """Render error fallback HTML for a failed deferred block.

    Resolution order:
    1. Per-route ``Suspense(error_block=...)`` rendered from the global
       ``error_template`` (caller should pass this as *suspense_error_block*)
    2. Global ``error_template`` + ``error_block`` from AppConfig
    3. Hardcoded default HTML

    The fallback ``render_block`` is CPU-bound, so it runs off the event loop
    (see :func:`_render_off_loop`) — the error path must not reintroduce the
    inline-on-loop blocking the main render path avoids.
    """
    error_ctx = {
        "error": error,
        "block_name": block_name,
        "deferred_key": deferred_key,
    }

    # 1. Per-route error_block (rendered from global error_template if set)
    tmpl_name = error_template
    blk_name = suspense_error_block or error_block

    if tmpl_name is not None:
        try:
            tmpl = env.get_template(tmpl_name)
            return await _render_off_loop(lambda: tmpl.render_block(blk_name, error_ctx))
        except Exception:
            logger.warning(
                "Suspense: failed to render error fallback block=%r from template=%r, "
                "falling back to default error HTML",
                blk_name,
                tmpl_name,
                exc_info=True,
            )

    # 3. Hardcoded default
    return _DEFAULT_ERROR_HTML.format(block_name=block_name)


# ---------------------------------------------------------------------------
# Core renderer
# ---------------------------------------------------------------------------


def _find_deferred_blocks(
    env: Environment,
    template_name: str,
    deferred_keys: set[str],
) -> dict[str, list[str]]:
    """Map each deferred context key to the template blocks that depend on it.

    Uses kida's ``block_metadata()`` static analysis to find blocks
    whose ``depends_on`` set intersects with the deferred keys.

    Parent blocks whose ``depends_on`` is a strict superset of another
    matched block are pruned — they would re-render the entire section
    for an OOB target that likely doesn't exist in the DOM.

    Returns ``{context_key: [block_name, ...]}`` — a key may affect
    multiple blocks, and a block may appear under multiple keys
    (de-duplicated during rendering).
    """
    key_to_blocks, _pruned = _find_deferred_blocks_with_pruning(env, template_name, deferred_keys)
    return key_to_blocks


def _find_deferred_blocks_with_pruning(
    env: Environment,
    template_name: str,
    deferred_keys: set[str],
) -> tuple[dict[str, list[str]], tuple[str, ...]]:
    """Like ``_find_deferred_blocks``, also returning pruned ancestor names."""
    template = env.get_template(template_name)
    metadata = rendered_blocks(template)

    raw_by_key: dict[str, list[str]] = {}
    for block_name, block_meta in metadata.items():
        for dep_path in block_meta.depends_on:
            root_key = dep_path.split(".")[0]
            if root_key in deferred_keys:
                raw_by_key.setdefault(root_key, []).append(block_name)

    key_to_blocks: dict[str, list[str]] = {}
    pruned: set[str] = set()
    for key, blocks in raw_by_key.items():
        unique = list(dict.fromkeys(blocks))
        if len(unique) <= 1:
            key_to_blocks[key] = unique
            continue
        deps_by_block = {b: metadata[b].depends_on for b in unique}
        kept = _prune_ancestor_blocks(unique, deps_by_block)
        key_to_blocks[key] = kept
        pruned.update(set(unique) - set(kept))

    return key_to_blocks, tuple(sorted(pruned))


def _prune_ancestor_blocks(
    blocks: list[str],
    deps_by_block: dict[str, frozenset[str]],
) -> list[str]:
    """Drop blocks whose depends_on is a strict superset of another block's.

    Parent blocks in the AST always accumulate the full dependency set
    of their children.  When both a parent (``page_content``) and a leaf
    (``stats_panel``) match a deferred key, the parent's ``depends_on``
    is a strict superset of the leaf's.  Re-rendering the parent as an
    OOB chunk is expensive and the target id rarely exists in the DOM.
    """
    drop: set[str] = set()
    for a in blocks:
        for b in blocks:
            if a == b:
                continue
            if deps_by_block[a] > deps_by_block[b]:
                drop.add(a)
                break
    return [b for b in blocks if b not in drop]


def _edges_from_key_blocks(
    key_to_blocks: Mapping[str, list[str] | tuple[str, ...]],
) -> tuple[DeferEdge, ...]:
    """Build feeds + couples edges from a key→leaf-blocks mapping."""
    edges: list[DeferEdge] = []
    block_owners: dict[str, list[str]] = {}
    for key in sorted(key_to_blocks):
        for block in key_to_blocks[key]:
            edges.append(DeferEdge("feeds", key, block))
            block_owners.setdefault(block, []).append(key)
    for owners in block_owners.values():
        unique = sorted(set(owners))
        if len(unique) < 2:
            continue
        edges.extend(
            DeferEdge("couples", left, right)
            for i, left in enumerate(unique)
            for right in unique[i + 1 :]
        )
    return tuple(edges)


def plan_defer_execution(
    env: Environment,
    template_name: str,
    deferred_keys: set[str] | frozenset[str],
    *,
    defer_blocks: tuple[str, ...] | None = None,
) -> DeferExecutionPlan:
    """Build an explicit defer execution DAG for *template_name*.

    Extends Suspense block discovery + ancestor-superset pruning into a
    frozen plan with ``feeds`` (key→block) and ``couples`` (shared-block)
    edges. Explicit ``defer_blocks`` bypasses discovery (same as runtime).
    """
    keys = tuple(sorted(deferred_keys))
    if defer_blocks is not None:
        blocks = tuple(dict.fromkeys(defer_blocks))
        # Explicit bypass: every deferred key feeds every listed block.
        # Coupling is retained when more than one key is present so #949
        # can still see "not independent" for opaque explicit plans.
        key_map = {key: list(blocks) for key in keys}
        return DeferExecutionPlan(
            template_name=template_name,
            deferred_keys=keys,
            blocks=blocks,
            key_to_blocks=tuple((key, tuple(blocks)) for key in keys),
            pruned_ancestors=(),
            edges=_edges_from_key_blocks(key_map),
            explicit_blocks=True,
        )

    key_to_blocks, pruned = _find_deferred_blocks_with_pruning(
        env, template_name, set(deferred_keys)
    )
    blocks = tuple(dict.fromkeys(block for key in keys for block in key_to_blocks.get(key, ())))
    frozen_map = tuple((key, tuple(key_to_blocks.get(key, ()))) for key in keys)
    return DeferExecutionPlan(
        template_name=template_name,
        deferred_keys=keys,
        blocks=blocks,
        key_to_blocks=frozen_map,
        pruned_ancestors=pruned,
        edges=_edges_from_key_blocks(key_to_blocks),
        explicit_blocks=False,
    )


def _should_wrap_in_layouts(
    layout_chain: Any,
    request: Any,
) -> bool:
    """Return True if the shell should be wrapped in the layout chain."""
    if layout_chain is None or not getattr(layout_chain, "layouts", ()):
        return False
    if request is None:
        return True
    # Mirror LayoutPage: skip layouts for narrow (non-boosted) fragment requests
    return not getattr(request, "is_narrow_fragment", False)


def _close_unstarted_awaitables(awaitables: dict[str, Awaitable[Any]]) -> None:
    """Close coroutine awaitables that validation rejected before scheduling."""
    for awaitable in awaitables.values():
        close = getattr(awaitable, "close", None)
        if callable(close):
            close()


def _has_opaque_dependencies(template: Template, deferred_keys: frozenset[str]) -> bool:
    """Recognize templates whose block metadata may miss ambient context reads."""
    from kida.nodes import CallBlock, Def, Embed, Extends, FromImport, Import, Include

    from chirp.contracts._kida_ast import compiled_template_tree

    tree = compiled_template_tree(template)
    metadata = template.template_metadata()
    if tree is None or metadata is None:
        return True
    if any(path.split(".", 1)[0] in deferred_keys for path in metadata.top_level_depends_on):
        return True

    # Includes can be pure yet read a deferred value without naming it in
    # the block. Dynamic names are omitted even from template.dependencies().
    work: list[Node] = [tree]
    while work:
        node = work.pop()
        if isinstance(node, (CallBlock, Def, Embed, Extends, FromImport, Import, Include)):
            return True
        work.extend(node.iter_child_nodes())
    return False


async def _resolve_deferred(
    unstarted: dict[str, Awaitable[Any]],
    schedule: tuple[str, ...],
    *,
    progressive: bool,
) -> AsyncGenerator[tuple[str, Any, Exception | None]]:
    async def resolve(key: str) -> tuple[str, Any, Exception | None]:
        try:
            return key, await unstarted.pop(key), None
        except Exception as exc:
            return key, None, exc

    if not progressive:
        # AnyIO's task group must exit in the task that entered it. Retain the
        # batched drain on other backends rather than hold its scope over a yield.
        outcomes: list[tuple[str, Any, Exception | None]] = []

        async def collect(key: str) -> None:
            outcomes.append(await resolve(key))

        async with anyio.create_task_group() as group:
            for key in schedule:
                group.start_soon(collect, key)
        for outcome in outcomes:
            yield outcome
        return

    # The consumer can close the stream from a different task. Retain the
    # resolver tasks directly instead of spanning yields with a task group.
    tasks = [asyncio.create_task(resolve(key)) for key in schedule]
    try:
        async for task in asyncio.as_completed(tasks):
            yield task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _render_off_loop[T](fn: Callable[[], T]) -> T:
    """Run a discrete, CPU-bound kida render off the event loop (issue #145).

    Each Suspense render (the shell ``template.render(...)`` and every deferred
    ``template.render_block(...)``) is a *complete* synchronous call that returns
    a full string — unlike ``Stream`` (one lazy progressive generator that cannot
    use ``run_sync``). So the correct tool is ``anyio.to_thread.run_sync`` *per
    render call*: it moves the blocking work to a worker thread so concurrent
    loop tasks make progress, while Suspense's progressiveness (shell first, then
    one OOB chunk per resolved awaitable) is preserved by ``render_suspense``
    yielding between calls. A single complete render on one worker thread also
    satisfies kida's single-thread renderer contract.

    The loop's contextvars are copied onto the worker (mirroring
    ``render_stream_async``) so ``get_request()`` and the live CSP nonce (#181)
    are visible inside template globals/filters during the render. anyio>=4 also
    copies the current context, but the explicit copy is the established,
    unambiguous pattern.
    """
    ctx = contextvars.copy_context()
    return await anyio.to_thread.run_sync(lambda: ctx.run(fn))


async def render_suspense(
    env: Environment,
    suspense: Suspense,
    *,
    is_htmx: bool = False,
    layout_chain: Any = None,
    layout_context: dict[str, Any] | None = None,
    request: Any = None,
    oob_registry: OOBRegistry | None = None,
    fragment_target_registry: FragmentTargetRegistry | None = None,
    error_template: str | None = None,
    error_block: str = "fallback",
) -> AsyncIterator[str]:
    """Render a ``Suspense`` return value as an async chunk stream.

    Yields:
        1. The full page shell (with ``DEFERRED`` sentinel for deferred values
           and ``CHIRP_DEFER_PENDING_KEY`` listing those keys), optionally
           wrapped in the layout chain
        2. One OOB swap chunk per deferred block as its data resolves

    On asyncio (including Pounce), independent blocks stream as loaders finish.
    Other AnyIO backends retain the batched deferred phase.

    Blocks to re-render are determined by:

    - ``suspense.defer_blocks`` — when set, renders exactly those blocks
      (bypasses static analysis entirely).
    - Otherwise, ``block_metadata().depends_on`` discovers blocks that
      reference deferred context keys, and ancestor blocks are pruned.

    Args:
        env: Kida template environment.
        suspense: The ``Suspense`` return value from a route handler.
        is_htmx: If ``True``, use ``hx-swap-oob`` formatting.
            If ``False``, use ``<template>`` + ``<script>`` pairs.
        layout_chain: Optional layout chain to wrap the shell in.
        layout_context: Context for layout templates (when layout_chain used).
        request: Request for fragment detection (when layout_chain used).
        oob_registry: Optional OOB registry for swap/wrap resolution.
        fragment_target_registry: Optional fragment target registry for
            replace-style boosted navigation that must skip outer layouts.
    """
    context = suspense.context
    template_name = suspense.template_name
    defer_map = suspense.defer_map
    use_htmx_fmt = is_htmx

    # Capture the live CSP nonce so initial-load <script> chunks survive a
    # nonce-based CSP (no 'unsafe-inline'). Empty string when nonces are off.
    from chirp.middleware.csp_nonce import csp_nonce as _csp_nonce

    _nonce = _csp_nonce()

    layout_ctx = layout_context if layout_context is not None else {}

    # -- Phase 1: Separate sync vs. async context --
    # Merge layout_context (cascade: shell_actions, current_user) so template can access it
    sync_ctx: dict[str, Any] = {}
    pending: dict[str, Awaitable[Any]] = {}

    for key, value in {**layout_ctx, **context}.items():
        if inspect.isawaitable(value):
            pending[key] = value
        else:
            sync_ctx[key] = value

    # -- Early validation: resolve the blocks to re-render BEFORE sending the
    # shell, for BOTH the explicit defer_blocks path and auto-discovery.
    # A misconfiguration (unknown defer_blocks, or auto-discovery finding no
    # blocks) then raises a clean ConfigurationError *before* any shell bytes
    # are flushed — never a half-rendered page with frozen skeletons + a 500.
    # The resolved list is reused in Phase 4 so discovery runs exactly once.
    # plan_defer_execution builds the explicit execution DAG (feeds/couples)
    # that AppCompiler also freezes for #948 / #949.
    blocks_to_render: list[str] = []
    defer_plan: DeferExecutionPlan | None = None
    template = env.get_template(template_name)
    if pending:
        available = set(template.list_blocks())
        if suspense.defer_blocks is not None:
            unknown = [b for b in suspense.defer_blocks if b not in available]
            if unknown:
                from chirp.contracts.utils import closest_match
                from chirp.errors import ConfigurationError

                _close_unstarted_awaitables(pending)
                hints = []
                for name in unknown:
                    suggestion = closest_match(name, available, max_dist=3)
                    if suggestion:
                        hints.append(f"  - '{name}': did you mean '{suggestion}'?")
                    else:
                        hints.append(f"  - '{name}'")
                hint_text = "\n".join(hints)
                msg = (
                    f"Suspense: defer_blocks contains unknown block(s) "
                    f"in template '{template_name}'.\n{hint_text}\n"
                    f"Available blocks: {sorted(available)}"
                )
                raise ConfigurationError(msg)
            defer_plan = plan_defer_execution(
                env,
                template_name,
                set(pending.keys()),
                defer_blocks=suspense.defer_blocks,
            )
            blocks_to_render = list(defer_plan.blocks)
        else:
            deferred_keys = set(pending.keys())
            defer_plan = plan_defer_execution(env, template_name, deferred_keys)
            blocks_to_render = list(defer_plan.blocks)
            if not blocks_to_render:
                from chirp.errors import ConfigurationError

                _close_unstarted_awaitables(pending)
                msg = (
                    f"Suspense: no blocks discovered for deferred keys "
                    f"{sorted(deferred_keys)!r} in template '{template_name}'. "
                    f"Deferred data would resolve but no OOB swaps would be sent — "
                    f"skeletons would remain. Use defer_blocks=(...) to list "
                    f"blocks explicitly."
                )
                raise ConfigurationError(msg)

    async def _wrap_shell(page_html: str, ctx: dict[str, Any]) -> str:
        if not _should_wrap_in_layouts(layout_chain, request):
            return page_html
        from chirp.pages.renderer import render_with_layouts

        htmx_target = (
            getattr(request, "htmx_target_id", getattr(request, "htmx_target", None))
            if request
            else None
        )
        is_history_restore = getattr(request, "is_history_restore", False) if request else False
        # render_with_layouts is a discrete, complete sync render (one
        # template.render_with_blocks per layout) — the same CPU-bound shape
        # _render_off_loop handles for the page body. Wrapping inline on the
        # loop here would re-block the LayoutSuspense path (#193) even though
        # the page body already rendered off-loop.
        return await _render_off_loop(
            lambda: render_with_layouts(
                env,
                layout_chain=layout_chain,
                page_html=page_html,
                context=ctx,
                htmx_target=htmx_target,
                is_history_restore=is_history_restore,
                fragment_target_registry=fragment_target_registry,
            )
        )

    async def _render_page_and_wrap(
        render_page: Callable[[], str], wrap_ctx: dict[str, Any]
    ) -> str:
        """Render the page body, wrap layouts, and finalize signal_connect."""
        ref_token = reset_referenced()
        try:
            page_html = await _render_off_loop(render_page)
            return await _wrap_shell(page_html, wrap_ctx)
        finally:
            restore_referenced(ref_token)

    # Fast path: no awaitables — render full page in one shot
    if not pending:
        sync_ctx = {**sync_ctx, CHIRP_DEFER_PENDING_KEY: frozenset()}
        yield await _render_page_and_wrap(
            lambda: template.render(sync_ctx),
            {**layout_ctx, **sync_ctx},
        )
        return

    # -- Phase 2: Render shell with DEFERRED sentinel for deferred keys --
    shell_ctx = {
        **sync_ctx,
        **dict.fromkeys(pending, DEFERRED),
        CHIRP_DEFER_PENDING_KEY: frozenset(pending),
    }
    resolved: dict[str, Any] = {}
    errors: dict[str, BaseException] = {}

    unstarted = dict(pending)

    async def _emit_error(deferred_key: str, target_id: str) -> str:
        """Render and OOB-wrap the error fallback for *deferred_key*.

        ``block_name`` is the *context key* (not the template block name),
        matching the historical Phase 3 behavior so existing error tests stay
        green (default HTML reads "Error loading data"; custom error blocks see
        ``block_name == "data"``).
        """
        fallback_html = await _render_error_html(
            env,
            block_name=deferred_key,
            deferred_key=deferred_key,
            error=errors[deferred_key],
            error_template=error_template,
            error_block=error_block,
            suspense_error_block=suspense.error_block,
        )
        if use_htmx_fmt:
            return format_oob_htmx(fallback_html, target_id)
        return format_oob_script(fallback_html, target_id, nonce=_nonce)

    async def _render_block(block_name: str) -> str:
        target_id = defer_map.get(block_name, block_name)
        failed_key = next((key for key in errors if key in block_keys[block_name]), None)
        if failed_key is not None:
            return await _emit_error(failed_key, target_id)

        block_ctx = {**sync_ctx, **resolved, CHIRP_DEFER_PENDING_KEY: frozenset()}
        try:
            block_html = await _render_off_loop(
                lambda: template.render_block(block_name, block_ctx)
            )
            if use_htmx_fmt:
                if oob_registry is not None:
                    swap, wrap = oob_registry.resolve_serialization(target_id)
                else:
                    swap, wrap = "true", True
                return format_oob_htmx(block_html, target_id, swap, wrap=wrap)
            else:
                return format_oob_script(block_html, target_id, nonce=_nonce)
        except Exception as exc:
            logger.warning(
                "Suspense: error rendering deferred block=%r in template=%r, "
                "target_id=%r — replacing with error indicator",
                block_name,
                template_name,
                target_id,
                exc_info=True,
            )
            error_html = await _render_error_html(
                env,
                block_name=block_name,
                deferred_key=block_name,
                error=exc,
                error_template=error_template,
                error_block=error_block,
                suspense_error_block=suspense.error_block,
            )
            if use_htmx_fmt:
                return format_oob_htmx(error_html, target_id)
            else:
                return format_oob_script(error_html, target_id, nonce=_nonce)

    try:
        yield await _render_page_and_wrap(
            lambda: template.render(shell_ctx),
            {**layout_ctx, **shell_ctx},
        )
        # The shell has been delivered. Plan when to emit each deferred block.
        block_metadata = rendered_blocks(template)
        block_keys: dict[str, frozenset[str]] = {}
        dependencies: dict[str, frozenset[str]] = {}
        all_keys = frozenset(pending)
        try:
            progressive = asyncio.current_task() is not None
        except RuntimeError:
            progressive = False
        opaque = (
            progressive
            and suspense.defer_blocks is None
            and len(all_keys) > 1
            and _has_opaque_dependencies(template, all_keys)
        )
        for block in blocks_to_render:
            meta = block_metadata.get(block)
            roots = {path.split(".", 1)[0] for path in meta.depends_on} if meta else set()
            block_keys[block] = all_keys.intersection(roots)
            if (
                not progressive
                or opaque
                or suspense.defer_blocks is not None
                or meta is None
                or meta.is_pure != "pure"
                or CHIRP_DEFER_PENDING_KEY in roots
            ):
                dependencies[block] = all_keys
            else:
                dependencies[block] = block_keys[block] or all_keys

        schedule = tuple(pending)
        if defer_plan is not None:
            independent = defer_plan.independent_keys()
            schedule = (
                *(key for key in defer_plan.deferred_keys if key in independent),
                *(key for key in pending if key not in independent),
            )
        unresolved = set(pending)
        async with aclosing(
            _resolve_deferred(unstarted, schedule, progressive=progressive)
        ) as outcomes:
            async for key, value, error in outcomes:
                unresolved.remove(key)
                if error is None:
                    resolved[key] = value
                else:
                    # A failed source affects only blocks that depend on it.
                    errors[key] = error
                    logger.warning(
                        "Suspense: deferred key=%r failed for template=%r",
                        key,
                        template_name,
                        exc_info=error,
                    )
                ready = [
                    block
                    for block, required in dependencies.items()
                    if required.isdisjoint(unresolved)
                ]
                for block in ready:
                    yield await _render_block(block)
                    del dependencies[block]
    finally:
        _close_unstarted_awaitables(unstarted)
