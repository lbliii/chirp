"""Browser live reload for development (SSE + mtime polling).

No extra dependencies: polls file mtimes on an interval and emits ``reload``
events. Works alongside Pounce's Python ``--reload`` so .py changes restart
the process while .html/.css edits trigger an in-browser refresh.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from contextvars import Context
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from chirp.app.state import PendingRoute, RuntimeAppState
from chirp.realtime.events import EventStream, SSEEvent

if TYPE_CHECKING:
    from chirp.config import AppConfig
    from chirp.templating.dev_template_reload import (
        TemplateReloadPlan,
        TemplateReloadPlanner,
        TemplateReloadSurface,
    )
    from chirp.templating.fragment_target_registry import FragmentTargetRegistry

# Stable path unlikely to collide with user routes
DEV_RELOAD_SSE_PATH = "/__chirp__/dev-reload"


class _TemplateReloadPlannerLike(Protocol):
    def plan_edit(
        self,
        filename: str | Path,
        surface: TemplateReloadSurface,
    ) -> TemplateReloadPlan: ...


class _TemplateReloadPlanPublisher:
    """Publish one stable plan per file revision across reload connections."""

    __slots__ = ("_cache", "_lock", "_planner")

    def __init__(self, planner: TemplateReloadPlanner) -> None:
        self._planner = planner
        self._lock = threading.Lock()
        self._cache: dict[
            str,
            tuple[tuple[int, int] | None, TemplateReloadSurface, TemplateReloadPlan],
        ] = {}

    def plan_edit(
        self,
        filename: str | Path,
        surface: TemplateReloadSurface,
    ) -> TemplateReloadPlan:
        path = Path(filename)
        key = str(path.resolve())
        try:
            stat = path.stat()
            fingerprint: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            fingerprint = None
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and cached[:2] == (fingerprint, surface):
                return cached[2]
            plan = self._planner.plan_edit(path, surface)
            if key not in self._cache and len(self._cache) >= 256:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (fingerprint, surface, plan)
            return plan


DEV_BROWSER_RELOAD_SNIPPET = f"""\
<script>
(function() {{
  if (window.__chirpDevReloadBooted) return;
  window.__chirpDevReloadBooted = true;
  if (window.__chirpDevReloadSource && window.__chirpDevReloadSource.close) {{
    try {{ window.__chirpDevReloadSource.close(); }} catch (e) {{}}
  }}
  var es = new EventSource("{DEV_RELOAD_SSE_PATH}");
  window.__chirpDevReloadSource = es;
  es.addEventListener("planner", function(evt) {{
    try {{
      var detail = JSON.parse(evt.data || "null");
      if (detail && typeof detail === "object") {{
        window.dispatchEvent(new CustomEvent("chirp:reload-plan", {{ detail: detail }}));
      }}
    }} catch (e) {{}}
  }});
  es.addEventListener("reload", function() {{ location.reload(); }});
  es.addEventListener("css", function() {{
    var t = Date.now();
    document.querySelectorAll('link[rel="stylesheet"]').forEach(function(l) {{
      var href = l.getAttribute("href");
      if (href) {{ l.setAttribute("href", href.split("?")[0] + "?_cr=" + t); }}
    }});
  }});
  es.onerror = function() {{ setTimeout(function() {{ location.reload(); }}, 2000); }};
}})();
</script>"""


def is_dev_browser_reload_enabled(config: AppConfig) -> bool:
    """Return whether dev browser reload should register browser-visible wiring."""
    return bool(config.dev_browser_reload and config.reload_include)


def _watch_roots(config: AppConfig) -> list[Path]:
    """Directories to scan for template/static changes."""
    roots: list[Path] = []
    cwd = Path.cwd().resolve()
    roots.append(cwd)

    td = config.template_dir
    if td:
        p = Path(td)
        if not p.is_absolute():
            p = cwd / p
        p = p.resolve()
        if p.is_dir():
            roots.append(p)

    sd = config.static_dir
    if sd:
        p = Path(sd)
        if not p.is_absolute():
            p = cwd / p
        p = p.resolve()
        if p.is_dir():
            roots.append(p)

    for extra in config.reload_dirs:
        p = Path(extra)
        if not p.is_absolute():
            p = cwd / p
        p = p.resolve()
        if p.is_dir():
            roots.append(p)

    for cdir in config.component_dirs:
        p = Path(cdir)
        if not p.is_absolute():
            p = cwd / p
        p = p.resolve()
        if p.is_dir():
            roots.append(p)

    # De-dupe preserving order
    seen: set[Path] = set()
    out: list[Path] = []
    for r in roots:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


_SKIP_DIRS = frozenset((".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache"))


def _iter_tracked_files(roots: list[Path], suffixes: tuple[str, ...]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        for suffix in suffixes:
            files.extend(
                p
                for p in root.rglob(f"*{suffix}")
                if not any(part in _SKIP_DIRS for part in p.parts)
            )
    # A template directory is often already under the working directory.
    return list(dict.fromkeys(files))


_POLL_INTERVAL = 0.45
_RECENT_INTERVAL = 0.06
_RECENT_TTL = 3.0
_RECENT_LIMIT = 8
type _Batch = tuple[SSEEvent, ...]
type _Mailbox = asyncio.Queue[_Batch | None]


class _ReloadScanner:
    """A single producer owns these timestamps and runs scans serially off-loop."""

    def __init__(self, config: AppConfig) -> None:
        self.roots = _watch_roots(config)
        self.suffixes = tuple(x.lower() for x in config.reload_include)
        self.files: list[Path] = []
        self.mtimes: dict[Path, float] = {}
        self.tick = 0

    def scan(self, recent: tuple[Path, ...] | None) -> list[Path]:
        if recent is None:
            if self.tick % 48 == 0 or not self.files:
                self.files = _iter_tracked_files(self.roots, self.suffixes)
                self.mtimes = {p: self.mtimes[p] for p in self.files if p in self.mtimes}
            self.tick += 1
        changed = []
        for path in self.files if recent is None else recent:
            try:
                stamp = path.stat().st_mtime
            except OSError:  # silent: An editor may replace the file between scans.
                continue
            previous = self.mtimes.get(path)
            if previous is None or stamp > previous:
                self.mtimes[path] = stamp
                if previous is not None:
                    changed.append(path)
        return changed


async def _reload_batches(
    config: AppConfig, planner: _TemplateReloadPlannerLike | None
) -> AsyncIterator[_Batch]:
    scanner = await asyncio.to_thread(_ReloadScanner, config)
    if not scanner.suffixes:
        return
    clock = asyncio.get_running_loop().time
    due = clock() + _POLL_INTERVAL
    recent: dict[Path, float] = {}
    while True:
        delay = max(0.0, due - clock())
        await asyncio.sleep(min(delay, _RECENT_INTERVAL) if recent else delay)
        now = clock()
        recent = {p: expiry for p, expiry in recent.items() if expiry > now}
        full = now >= due
        if not full and not recent:
            continue
        changed = await asyncio.to_thread(scanner.scan, None if full else tuple(recent))
        if full:
            due = clock() + _POLL_INTERVAL
        if changed:
            for path in changed:
                if path in recent or len(recent) < _RECENT_LIMIT:
                    recent[path] = clock() + _RECENT_TTL
            events = await asyncio.to_thread(_template_reload_plan_events, changed, planner)
            kind = "css" if all(p.suffix.lower() == ".css" for p in changed) else "reload"
            yield (*events, SSEEvent(data=kind, event=kind))


def _offer(mailbox: _Mailbox, batch: _Batch | None) -> None:
    """Keep at most one pending batch. CSS must never displace a full refresh."""
    if mailbox.full():
        pending = mailbox.get_nowait()
        if batch and pending and batch[-1].event == "css":
            batch = pending
    mailbox.put_nowait(batch)


class _ReloadHub:
    """One scanner per app and event loop, only while browsers are listening."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._groups: dict[asyncio.AbstractEventLoop, tuple[set[_Mailbox], asyncio.Task[None]]] = {}

    async def _publish(
        self, clients: set[_Mailbox], planner: _TemplateReloadPlannerLike | None
    ) -> None:
        try:
            async for batch in _reload_batches(self.config, planner):
                for mailbox in clients:
                    _offer(mailbox, batch)
        finally:
            for mailbox in clients:
                _offer(mailbox, None)

    async def stream(self, planner: _TemplateReloadPlannerLike | None) -> AsyncIterator[SSEEvent]:
        loop = asyncio.get_running_loop()
        mailbox: _Mailbox = asyncio.Queue(maxsize=1)
        # Only the group index crosses threads. Queues and client sets stay on their loop.
        with self._lock:
            group = self._groups.get(loop)
            if group is None or group[1].done():
                clients = {mailbox}
                task = loop.create_task(self._publish(clients, planner), context=Context())
                self._groups[loop] = (clients, task)
            else:
                clients, task = group
                clients.add(mailbox)
        try:
            while (batch := await mailbox.get()) is not None:
                for event in batch:
                    yield event
            await task  # Propagate a failed scan to the stream.
        finally:
            clients.remove(mailbox)
            if not clients:
                with self._lock:
                    current = self._groups.get(loop)
                    if current is not None and current[1] is task:
                        del self._groups[loop]
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def _template_reload_plan_events(
    changed_paths: list[Path],
    planner: _TemplateReloadPlannerLike | None,
) -> tuple[SSEEvent, ...]:
    """Return redacted planner records for changed HTML before full reload."""
    if planner is None:
        return ()
    from chirp.templating.dev_template_reload import TemplateReloadSurface

    surface = TemplateReloadSurface()
    events = []
    for path in sorted(set(changed_paths)):
        if path.suffix.lower() != ".html":
            continue
        events.append(_template_reload_plan_event(planner.plan_edit(path, surface)))
    return tuple(events)


def _template_reload_plan_event(plan: TemplateReloadPlan) -> SSEEvent:
    """Serialize only the public-safe fields approved for DevTools."""
    payload = {
        "schema_version": 1,
        "revision": plan.revision,
        "outcome": plan.outcome,
        "reason": plan.reason,
        "template_name": plan.template_name,
        "changed_blocks": list(plan.changed_blocks),
        "added_blocks": list(plan.added_blocks),
        "removed_blocks": list(plan.removed_blocks),
        "target_id": plan.target_id,
        "error_type": plan.error_type,
        "error_line": plan.error_line,
        "requires_response_validation": plan.requires_response_validation,
    }
    return SSEEvent(
        data=json.dumps(payload, sort_keys=True, separators=(",", ":")),
        event="planner",
    )


def _build_template_reload_planner(
    runtime_state: RuntimeAppState | None,
    fragment_targets: FragmentTargetRegistry | None,
) -> _TemplateReloadPlannerLike | None:
    """Build the shared planner lazily after app freeze publishes its graph."""
    if runtime_state is None:
        return None
    env = runtime_state.kida_env
    if env is None:
        return None
    from chirp.templating.dev_template_reload import (
        TemplateReloadPlanner,
        build_template_reload_inventory,
    )

    inventory = build_template_reload_inventory(
        env,
        runtime_state.hypermedia_program,
        fragment_targets,
    )
    return _TemplateReloadPlanPublisher(TemplateReloadPlanner(env, inventory))


def make_dev_reload_pending_route(
    config: AppConfig,
    runtime_state: RuntimeAppState | None = None,
    fragment_targets: FragmentTargetRegistry | None = None,
) -> PendingRoute:
    """Return a pending route for the dev-reload SSE stream."""
    planner: _TemplateReloadPlannerLike | None = None
    planner_ready = False
    planner_lock = threading.Lock()
    hub = _ReloadHub(config)

    def _planner() -> _TemplateReloadPlannerLike | None:
        nonlocal planner, planner_ready
        with planner_lock:
            if not planner_ready:
                planner = _build_template_reload_planner(runtime_state, fragment_targets)
                planner_ready = True
            return planner

    def _handler() -> EventStream:
        return EventStream(hub.stream(_planner()))

    return PendingRoute(
        DEV_RELOAD_SSE_PATH,
        _handler,
        ["GET"],
        name="chirp_dev_browser_reload",
        referenced=True,
    )
