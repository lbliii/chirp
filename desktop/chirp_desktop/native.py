"""Native window calls a desktop page may ask for, through the bridge.

A page in the window cannot open a dialog, choose a file path, or write a file.
The app registers a short list of named native operations, and each one is a
bridge operation with typed fields (see bridge.py). The page posts to
/_perch/bridge/<name>; WindowSession has already checked the window cookie,
Host and Origin.

Three kinds of operation:

* folder(name): the user picks a folder in the native picker. Python gets the
  path. The page gets only what the handler returns.
* export(name): Python makes the bytes first, then the user picks where to save
  them in the native save dialog. The page never sends a path or file contents.
* flush(name): the page sends unsaved form state (a composer draft). perch.js
  sends it while the user types, when the window hides, and once more before
  the window closes.

The dialog is the consent: nothing touches the disk outside a path the user
just picked. Only one dialog is open at a time.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import os
import tempfile
import threading
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .bridge import BridgeError, Field, NativeBridge, Value
from .lifecycle import CloseRequest

logger = logging.getLogger(__name__)

PERCH_SCRIPT_PATH = "/_perch/perch.js"
#: How long the close path waits for the page to send its last drafts.
FLUSH_DEADLINE = 2.0
MAX_EXPORT_BYTES = 64 * 1024 * 1024


class Dialogs(Protocol):
    """The native dialogs one window offers. Methods block until the user answers."""

    def pick_folder(self) -> Path | None: ...

    def save_file(self, suggested_name: str) -> Path | None: ...


class WindowDialogs:
    """Dialogs on one pywebview window. pywebview runs them on the GUI thread."""

    def __init__(self, window: Any) -> None:
        self._window = window

    def pick_folder(self) -> Path | None:
        import webview

        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return Path(picked[0]) if picked else None

    def save_file(self, suggested_name: str) -> Path | None:
        import webview

        picked = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=suggested_name
        )
        if not picked:
            return None
        return Path(picked if isinstance(picked, str) else picked[0])


FolderHandler = Callable[[Path, dict[str, Value]], Mapping[str, Any] | Awaitable[Mapping[str, Any]]]
ExportHandler = Callable[[dict[str, Value]], "Export | Awaitable[Export]"]
FlushHandler = Callable[[dict[str, Value]], Mapping[str, Any] | None | Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class Export:
    """What an export handler returns: the bytes and the name the save dialog suggests."""

    content: bytes | str
    suggested_name: str

    def data(self) -> bytes:
        body = self.content.encode("utf-8") if isinstance(self.content, str) else self.content
        if not isinstance(body, bytes):
            raise TypeError("Export content is bytes or str.")
        if len(body) > MAX_EXPORT_BYTES:
            raise ValueError("Export is larger than the export limit.")
        return body


async def _maybe(result: Any) -> Any:
    return await result if inspect.isawaitable(result) else result


class NativeAccess:
    """The native operations one desktop app allows. Nothing is allowed by default."""

    def __init__(self, bridge: NativeBridge | None = None) -> None:
        self.bridge = bridge if bridge is not None else NativeBridge()
        self._dialogs: Dialogs | None = None
        self._dialog_lock = threading.Lock()
        self._flush_names: list[str] = []
        self._window: Any = None
        self._close_lock = threading.Lock()
        self._flushing = False
        self._flushed = False

    # -- registration ---------------------------------------------------

    def folder(
        self, name: str, *, fields: Mapping[str, Field] | None = None
    ) -> Callable[[FolderHandler], FolderHandler]:
        """Register handler(path, values): runs after the user picks a folder."""

        def register(handler: FolderHandler) -> FolderHandler:
            async def run(values: dict[str, Value]) -> Mapping[str, Any]:
                picked = await self._dialog(lambda d: d.pick_folder())
                if picked is None:
                    return {"cancelled": True}
                return dict(await _maybe(handler(picked, values)) or {})

            self.bridge.operation(name, fields=fields)(run)
            return handler

        return register

    def export(
        self, name: str, *, fields: Mapping[str, Field] | None = None
    ) -> Callable[[ExportHandler], ExportHandler]:
        """Register handler(values) -> Export. The user then picks where it is saved."""

        def register(handler: ExportHandler) -> ExportHandler:
            async def run(values: dict[str, Value]) -> Mapping[str, Any]:
                made = await _maybe(handler(values))
                if not isinstance(made, Export):
                    raise TypeError("An export handler returns Export(content, suggested_name).")
                data = made.data()
                suggested = Path(made.suggested_name).name or "export"
                target = await self._dialog(lambda d: d.save_file(suggested))
                if target is None:
                    return {"cancelled": True}
                await asyncio.to_thread(_write_atomically, target, data)
                return {"saved": True, "name": target.name}

            self.bridge.operation(name, fields=fields)(run)
            return handler

        return register

    def flush(
        self, name: str, *, fields: Mapping[str, Field] | None = None
    ) -> Callable[[FlushHandler], FlushHandler]:
        """Register handler(values) for unsaved page state, posted by forms marked data-perch-flush."""

        def register(handler: FlushHandler) -> FlushHandler:
            async def run(values: dict[str, Value]) -> Mapping[str, Any]:
                result = await _maybe(handler(values))
                return dict(result) if isinstance(result, Mapping) else {"saved": True}

            self.bridge.operation(name, fields=fields)(run)
            self._flush_names.append(name)
            return handler

        return register

    @property
    def flush_names(self) -> tuple[str, ...]:
        return tuple(self._flush_names)

    # -- window binding ---------------------------------------------------

    def bind_window(self, window: Any, dialogs: Dialogs | None = None) -> None:
        """Called by run_app once the window exists. Headless mode never calls it."""
        self._window = window
        self._dialogs = dialogs if dialogs is not None else WindowDialogs(window)
        self._flushed = False
        self._flushing = False

    async def _dialog(self, ask: Callable[[Dialogs], Path | None]) -> Path | None:
        dialogs = self._dialogs
        if dialogs is None:
            raise BridgeError(503, "native dialogs are not available without a window")
        if not self._dialog_lock.acquire(blocking=False):
            raise BridgeError(409, "a dialog is already open")
        try:
            return await asyncio.to_thread(ask, dialogs)
        finally:
            self._dialog_lock.release()

    # -- close ------------------------------------------------------------

    def on_close_requested(self, request: CloseRequest) -> bool:
        """Close hook. Hold the first close, let the page flush, then close for real.

        Runs on the GUI thread, so it never waits: it starts a worker that asks the
        page to send its drafts (bounded by FLUSH_DEADLINE) and then destroys the
        window. That second close passes straight through.
        """
        with self._close_lock:
            if self._flushed or not self._flush_names or self._window is None:
                return True
            if self._flushing:
                return False
            self._flushing = True
        threading.Thread(target=self._flush_then_close, name="perch-flush", daemon=True).start()
        return False

    def _flush_then_close(self) -> None:
        window = self._window
        done = threading.Event()

        def ask() -> None:
            try:
                window.evaluate_js("window.Perch ? window.Perch.flushAll() : null")
            except Exception:
                logger.exception("The page did not answer the flush before close.")
            finally:
                done.set()

        threading.Thread(target=ask, name="perch-flush-js", daemon=True).start()
        if not done.wait(FLUSH_DEADLINE):
            logger.warning(
                "The page took longer than %.1fs to flush; closing anyway.", FLUSH_DEADLINE
            )
        with self._close_lock:
            self._flushed = True
            self._flushing = False
        try:
            window.destroy()
        except Exception:
            logger.exception("Could not close the window after flushing.")


def _write_atomically(target: Path, data: bytes) -> None:
    target = target.expanduser()
    fd, temporary = tempfile.mkstemp(prefix=".perch-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


# Keyed by identity, like bridge.attach: one desktop process serves one app.
_WIRED: dict[int, tuple[object, NativeAccess]] = {}


def attach_native(app: object, access: NativeAccess) -> NativeAccess:
    """Let run_app bind the window and the close hook for app."""
    _WIRED[id(app)] = (app, access)
    return access


def native_for(app: object) -> NativeAccess | None:
    entry = _WIRED.get(id(app))
    return entry[1] if entry is not None and entry[0] is app else None


#: The desktop-only page script. Served from Python so a frozen bundle needs no data file.
PERCH_JS = r"""(() => {
  if (window.Perch) return;
  const BRIDGE = "/_perch/bridge/";
  const DEBOUNCE = 400;
  const timers = new WeakMap();
  function fields(form) {
    const out = {};
    for (const [k, v] of new FormData(form)) if (typeof v === "string" && /^[a-z][a-z0-9_]*$/.test(k)) out[k] = v;
    return out;
  }
  async function call(name, values) {
    const res = await fetch(BRIDGE + name, {
      method: "POST", credentials: "same-origin", keepalive: true,
      headers: {"content-type": "application/json", "accept": "application/json"},
      body: JSON.stringify(values || {}),
    });
    let body = {};
    try { body = await res.json(); } catch (_) {}
    if (!res.ok || !body.ok) {
      const err = new Error(body.error || ("native call failed: " + res.status));
      err.status = res.status;
      document.dispatchEvent(new CustomEvent("perch:error", {detail: {name, status: res.status, error: err.message}}));
      throw err;
    }
    return body.result;
  }
  function flush(form) {
    const name = form.getAttribute("data-perch-flush");
    clearTimeout(timers.get(form));
    timers.delete(form);
    return call(name, fields(form)).catch(() => null);
  }
  function flushAll() {
    return Promise.all([...document.querySelectorAll("form[data-perch-flush]")].map(flush)).then(() => true);
  }
  document.addEventListener("input", (e) => {
    const form = e.target && e.target.closest && e.target.closest("form[data-perch-flush]");
    if (!form) return;
    clearTimeout(timers.get(form));
    timers.set(form, setTimeout(() => flush(form), DEBOUNCE));
  }, true);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flushAll(); });
  window.addEventListener("pagehide", flushAll);
  document.addEventListener("htmx:beforeRequest", (e) => {
    const t = e.detail && e.detail.elt;
    if (t && t.tagName === "A") flushAll();
  });
  document.addEventListener("click", (e) => {
    const el = e.target && e.target.closest && e.target.closest("[data-perch-call]");
    if (!el) return;
    e.preventDefault();
    const values = {};
    for (const a of el.attributes) if (a.name.startsWith("data-perch-field-")) values[a.name.slice(17).replace(/-/g, "_")] = a.value;
    el.setAttribute("aria-busy", "true");
    call(el.getAttribute("data-perch-call"), values)
      .then((result) => el.dispatchEvent(new CustomEvent("perch:result", {bubbles: true, detail: result})))
      .catch(() => null)
      .finally(() => el.removeAttribute("aria-busy"));
  });
  window.Perch = {call, flushAll};
})();
"""


__all__ = [
    "FLUSH_DEADLINE",
    "PERCH_JS",
    "PERCH_SCRIPT_PATH",
    "Dialogs",
    "Export",
    "NativeAccess",
    "WindowDialogs",
    "attach_native",
    "native_for",
]
