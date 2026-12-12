"""Open a Plume route tree as a working desktop app, not static screens.

One entry point builds the Chirp app with Plume's route_app and wires what makes
it an app inside the Perch window:

* Python handlers for posts (Plume Actions), data loaders and live streams are
  handed to route_app. Plume owns those routes; this module only checks, before
  any window opens, that the tree and the handlers agree.
* The live hub is closed on shutdown, and publish() is safe to call from any
  thread (a native callback, a worker, an agent client).
* Native operations (folder picker, export or save, draft flush on close) are
  registered on a NativeAccess and reach the page only through the bridge.
* perch.js, the desktop page script, is served by the app and added to every
  full page.

    desk = PlumeDesktop("app", actions=actions, live=hub)

    @desk.native.folder("project.open")
    def opened(path, values):
        return {"name": path.name}

    app = desk.app          # [tool.perch] app = "myapp.desktop:app"
    desk.run(title="Notes") # or perch run

Nothing here imports Plume until PlumeDesktop is built, so the Perch package
keeps working without Plume installed.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from chirp import Response

from .bridge import attach
from .native import PERCH_JS, PERCH_SCRIPT_PATH, NativeAccess, attach_native

logger = logging.getLogger(__name__)

#: Which Plume work adds each keyword, for the error when it is missing.
FEATURES = {
    "actions": "form submissions (plume.actions.Actions)",
    "loaders": "Python data loaders (plume.loaders.Loaders)",
    "services": "Python data loaders (services passed to loaders)",
    "live": "live data (plume.live.LiveHub)",
    "live_authorize": "live data (stream authorization)",
}
_NONCE = re.compile(r'<script\b[^>]*\snonce="([A-Za-z0-9+/=_-]{8,128})"')


class DesktopWiringError(RuntimeError):
    """The tree, its handlers and the installed Plume do not fit together. Raised before any window."""


def _default_route_app() -> Callable[..., Any]:
    try:
        from plume.chirp_plugin import route_app
    except ImportError as exc:
        raise DesktopWiringError(
            "Install plume-pages to open a Plume route tree in the desktop window."
        ) from exc
    return route_app


def _named_parameters(func: Callable[..., Any]) -> set[str]:
    return {
        name
        for name, p in inspect.signature(func).parameters.items()
        if p.kind in (p.KEYWORD_ONLY, p.POSITIONAL_OR_KEYWORD)
    }


def _load_tree(directory: Path, **registries: Any) -> Any | None:
    """Load the tree once to check it. Loader registries go along, so pages that name loaders load."""
    try:
        from plume.routes import RouteTree
    except ImportError:
        return None
    given = {k: v for k, v in registries.items() if v is not None}
    accepted = _named_parameters(RouteTree.load)
    return RouteTree.load(directory, **{k: v for k, v in given.items() if k in accepted})


class PlumeDesktop:
    """One Plume route tree, its Python handlers and its native operations, as one desktop app."""

    def __init__(
        self,
        directory: str | Path,
        *,
        actions: Any = None,
        loaders: Any = None,
        services: Any = None,
        live: Any = None,
        live_authorize: Any = None,
        own_posts: Iterable[str] = (),
        native: NativeAccess | None = None,
        prefix: str = "/",
        route_app: Callable[..., Any] | None = None,
        **config: Any,
    ) -> None:
        self.directory = Path(directory)
        build = route_app if route_app is not None else _default_route_app()
        features = {
            "actions": actions,
            "loaders": loaders,
            "services": services,
            "live": live,
            "live_authorize": live_authorize,
        }
        features = {k: v for k, v in features.items() if v is not None}
        accepted = _named_parameters(build)
        missing = [k for k in features if k not in accepted]
        if missing:
            needs = "; ".join(f"{k}= needs {FEATURES[k]}" for k in missing)
            raise DesktopWiringError(f"This Plume cannot take {', '.join(missing)}. {needs}.")
        if live_authorize is not None and live is None:
            raise DesktopWiringError("live_authorize was given without a live hub.")
        self.live = live
        self._check_tree(actions, live, set(own_posts), loaders=loaders, services=services)

        self.app = build(self.directory, prefix=prefix, **features, **config)
        self.native = native if native is not None else NativeAccess()
        attach(self.app, self.native.bridge)
        attach_native(self.app, self.native)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_lock = threading.Lock()
        self._wire_lifecycle()
        self._wire_script()

    # -- checks before any window ----------------------------------------

    def _check_tree(self, actions: Any, live: Any, own_posts: set[str], **registries: Any) -> None:
        tree = _load_tree(self.directory, **registries)
        if tree is None:
            return
        posts = tree.posts() if hasattr(tree, "posts") else []
        unhandled = sorted(
            {
                f"{path} (in {rel})"
                for path, rel, _ in posts
                if path not in own_posts and (actions is None or path not in actions)
            }
        )
        if unhandled:
            raise DesktopWiringError(
                "These posts have no handler, so they would do nothing in the window: "
                + ", ".join(unhandled)
                + ". Register them on Actions, or list your own Chirp routes in own_posts."
            )
        has_live = bool(getattr(tree, "has_live", False))
        if has_live and live is None:
            raise DesktopWiringError(
                "This tree declares @live entries. Pass live=LiveHub() so they can update."
            )
        if live is not None and not has_live:
            logger.warning(
                "A live hub was given, but no page in %s declares @live.", self.directory
            )

    # -- lifecycle --------------------------------------------------------

    def _wire_lifecycle(self) -> None:
        def started() -> None:
            with self._loop_lock:
                self._loop = asyncio.get_running_loop()

        async def stopped() -> None:
            with self._loop_lock:
                self._loop = None
            if self.live is not None and hasattr(self.live, "close_all"):
                self.live.close_all()

        self.app.on_startup(_async(started))
        self.app.on_shutdown(stopped)

    def publish(self, topic: str, payload: object) -> bool:
        """Publish to the live hub from any thread. False when the app is not serving.

        Topic and payload errors from the hub (UnknownTopic, PayloadRejected) are
        raised on the server loop and logged, because the caller has moved on.
        """
        if self.live is None:
            raise DesktopWiringError("publish() needs a live hub. Pass live=LiveHub().")
        with self._loop_lock:
            loop = self._loop
        if loop is None or loop.is_closed():
            return False
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self.live.publish(topic, payload)
            return True

        def deliver() -> None:
            try:
                self.live.publish(topic, payload)
            except Exception:
                logger.exception("Live publish to %s was rejected.", topic)

        try:
            loop.call_soon_threadsafe(deliver)
        except RuntimeError:  # the loop closed between the check and the call
            return False
        return True

    # -- page script ------------------------------------------------------

    def _wire_script(self) -> None:
        source = PERCH_JS

        async def perch_script() -> Any:
            return (
                Response(source)
                .with_content_type("text/javascript; charset=utf-8")
                .with_header("Cache-Control", "no-cache")
            )

        self.app.route(PERCH_SCRIPT_PATH, name="perch.script")(perch_script)

        async def add_script(request: Any, call_next: Any) -> Any:
            response = await call_next(request)
            return _with_script(response)

        self.app.add_middleware(add_script)

    # -- running ----------------------------------------------------------

    def run(self, *, title: str, **options: Any) -> Any:
        """Open the window. Same options as chirp_desktop.host.run_app."""
        from .host import run_app

        return run_app(self.app, title=title, **options)


def _async(func: Callable[[], None]) -> Callable[[], Any]:
    async def run() -> None:
        func()

    return run


def _with_script(response: Any) -> Any:
    """Add the perch.js tag to a full HTML document. Fragments and streams pass through."""
    if not isinstance(response, Response) or not response.content_type.startswith("text/html"):
        return response
    body = response.body
    text = body.decode("utf-8") if isinstance(body, bytes) else body
    if "</head>" not in text or PERCH_SCRIPT_PATH in text:
        return response
    nonce = _NONCE.search(text)
    attr = f' nonce="{nonce.group(1)}"' if nonce else ""
    tag = f'<script src="{PERCH_SCRIPT_PATH}" defer{attr}></script>\n'
    text = text.replace("</head>", tag + "</head>", 1)
    return _replace_body(response, text)


def _replace_body(response: Any, text: str) -> Any:
    import dataclasses

    return dataclasses.replace(response, body=text)


__all__ = ["FEATURES", "DesktopWiringError", "PlumeDesktop"]
