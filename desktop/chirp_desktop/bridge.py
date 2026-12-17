"""Named operations a desktop page may call through its window session.

A desktop page cannot run Python. It can only post to a path. The bridge is the
small, explicit list of paths under /_perch/bridge/ that reach application code
from inside the window, for example handing a message to a local agent.

Rules the bridge enforces:

* Only WindowSession calls it, after the window cookie, Host and Origin checks
  pass. A web deployment never wraps the app in WindowSession, so these paths do
  not exist there.
* Each operation is registered by name with a fixed set of typed fields. Unknown
  names are 404. Unknown, missing or ill-typed fields are 400. Nothing in the
  request chooses code to run, a module to import, or a file to open.
* POST only, form or JSON bodies only, and a small body limit.
* Replies are JSON. An operation registered with redirect sends a no-script form
  post back to that fixed app path with 303. The request never picks the target.
* A failing handler returns a generic 500. The traceback stays in the log.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

from pounce import Receive, Scope, Send

PREFIX = "/_perch/bridge/"
MAX_BODY = 16_384
_NAME = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
_FIELD = re.compile(r"[a-z][a-z0-9_]*")
_INT = re.compile(r"-?[0-9]{1,18}")
_TRUE = frozenset({"true", "on", "1", "yes"})
_FALSE = frozenset({"false", "off", "0", "no", ""})

logger = logging.getLogger(__name__)

Value = str | int | bool
Handler = Callable[[dict[str, Value]], Mapping[str, Any] | Awaitable[Mapping[str, Any]]]


class BridgeError(Exception):
    """Raise from a handler to answer with this status and a short, safe message."""

    def __init__(self, status: int, message: str) -> None:
        if not 400 <= status <= 599:
            raise ValueError("A bridge error status is 4xx or 5xx.")
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True, slots=True)
class Field:
    """One typed input. kind is str, int, or bool."""

    kind: type = str
    max_length: int = 1_000
    required: bool = True

    def __post_init__(self) -> None:
        if self.kind not in (str, int, bool):
            raise TypeError("A bridge field is str, int, or bool.")
        if self.max_length < 1:
            raise ValueError("max_length must be at least 1.")

    def parse(self, raw: object) -> Value:
        if self.kind is bool:
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str) and raw.lower() in _TRUE | _FALSE:
                return raw.lower() in _TRUE
            raise ValueError("expected true or false")
        if self.kind is int:
            if isinstance(raw, int) and not isinstance(raw, bool):
                return raw
            if isinstance(raw, str) and _INT.fullmatch(raw):
                return int(raw)
            raise ValueError("expected a whole number")
        if not isinstance(raw, str):
            raise ValueError("expected text")  # noqa: TRY004 - a 400, not a programming error
        if len(raw) > self.max_length:
            raise ValueError(f"longer than {self.max_length} characters")
        return raw


@dataclass(frozen=True, slots=True)
class Operation:
    name: str
    fields: Mapping[str, Field]
    handler: Handler
    redirect: str | None = None


@dataclass(slots=True)
class NativeBridge:
    """The operations one desktop app exposes to its pages."""

    max_body: int = MAX_BODY
    _operations: dict[str, Operation] = field(default_factory=dict)

    def operation(
        self,
        name: str,
        *,
        fields: Mapping[str, Field] | None = None,
        redirect: str | None = None,
    ) -> Callable[[Handler], Handler]:
        """Register handler(values) under name. Returns the handler unchanged."""
        if not _NAME.fullmatch(name):
            raise ValueError(f"Bridge operation names are dotted lower_snake_case: {name!r}")
        if name in self._operations:
            raise ValueError(f"Bridge operation {name!r} is already registered.")
        declared = dict(fields or {})
        for key, spec in declared.items():
            if not _FIELD.fullmatch(key) or not isinstance(spec, Field):
                raise ValueError(f"Bridge field {key!r} needs a lower_snake_case name and a Field.")
        if redirect is not None and (not redirect.startswith("/") or redirect.startswith("//")):
            raise ValueError("redirect must be an app path that starts with a single /.")

        def register(handler: Handler) -> Handler:
            if not callable(handler):
                raise TypeError("A bridge handler must be callable.")
            self._operations[name] = Operation(name, declared, handler, redirect)
            return handler

        return register

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._operations))

    @staticmethod
    def path(name: str) -> str:
        """The path a page posts to for name."""
        return PREFIX + name

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one bridge request. WindowSession calls this only after its checks pass."""
        name = scope["path"][len(PREFIX) :]
        operation = self._operations.get(name)
        if operation is None:
            await _json(send, 404, {"ok": False, "error": "unknown operation"})
            return
        if scope["method"] != "POST":
            await _json(send, 405, {"ok": False, "error": "use POST"}, [(b"allow", b"POST")])
            return
        headers = dict(scope["headers"])
        media = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        if media not in {b"application/x-www-form-urlencoded", b"application/json"}:
            await _json(send, 415, {"ok": False, "error": "send a form or JSON body"})
            return
        body = await _read_body(receive, self.max_body)
        if body is None:
            await _json(send, 413, {"ok": False, "error": "body too large"})
            return
        try:
            raw = _decode(body, media)
            values = _validate(operation, raw)
        except ValueError as exc:
            await _json(send, 400, {"ok": False, "error": str(exc)})
            return
        try:
            payload = json.dumps({"ok": True, "result": await _run(operation, values)})
        except BridgeError as exc:
            await _json(send, exc.status, {"ok": False, "error": exc.message})
            return
        except Exception:
            logger.exception("Bridge operation %s failed", name)
            await _json(send, 500, {"ok": False, "error": "operation failed"})
            return
        accept = headers.get(b"accept", b"")
        if (
            operation.redirect is not None
            and b"text/html" in accept
            and media != b"application/json"
        ):
            await _reply(send, 303, b"", [(b"location", operation.redirect.encode())])
            return
        await _reply(send, 200, payload.encode(), [(b"content-type", b"application/json")])


async def _run(operation: Operation, values: dict[str, Value]) -> dict[str, Any]:
    result = operation.handler(values)
    if inspect.isawaitable(result):
        result = await result
    if not isinstance(result, Mapping):
        raise TypeError("A bridge handler must return a mapping.")
    return dict(result)


def _decode(body: bytes, media: bytes) -> dict[str, object]:
    if media == b"application/json":
        try:
            raw = json.loads(body or b"{}")
        except json.JSONDecodeError:
            raise ValueError("body is not valid JSON") from None
        if not isinstance(raw, dict):
            raise ValueError("JSON body must be an object")
        return raw
    pairs = parse_qsl(body.decode("utf-8", "strict"), keep_blank_values=True, strict_parsing=False)
    raw: dict[str, object] = {}
    for key, value in pairs:
        if key in raw:
            raise ValueError(f"field {key!r} was sent twice")
        raw[key] = value
    return raw


def _validate(operation: Operation, raw: Mapping[str, object]) -> dict[str, Value]:
    unknown = sorted(set(raw) - set(operation.fields))
    if unknown:
        raise ValueError(f"unknown field {unknown[0]!r}")
    values: dict[str, Value] = {}
    for key, spec in operation.fields.items():
        if key not in raw:
            if spec.required:
                raise ValueError(f"missing field {key!r}")
            continue
        try:
            values[key] = spec.parse(raw[key])
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from None
    return values


async def _read_body(receive: Receive, limit: int) -> bytes | None:
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return b"".join(chunks)
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


async def _json(
    send: Send,
    status: int,
    payload: Mapping[str, Any],
    extra: list[tuple[bytes, bytes]] | None = None,
) -> None:
    headers = [(b"content-type", b"application/json"), *(extra or [])]
    await _reply(send, status, json.dumps(payload).encode(), headers)


async def _reply(send: Send, status: int, body: bytes, headers: list[tuple[bytes, bytes]]) -> None:
    headers = [*headers, (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


# Keyed by identity: a chirp App is not hashable by value and takes no weak
# references. A desktop process serves one app for its lifetime.
_ATTACHED: dict[int, tuple[object, NativeBridge]] = {}


def attach(app: object, bridge: NativeBridge) -> NativeBridge:
    """Give app a bridge. The desktop window serves it; a web server never sees it."""
    _ATTACHED[id(app)] = (app, bridge)
    return bridge


def bridge_for(app: object) -> NativeBridge | None:
    entry = _ATTACHED.get(id(app))
    return entry[1] if entry is not None and entry[0] is app else None


def agent_operations(
    bridge: NativeBridge,
    send: Callable[[str, str], Mapping[str, Any] | Awaitable[Mapping[str, Any]]],
    *,
    redirect: str | None = None,
) -> None:
    """Register agent.send: hand one message to a named local agent.

    send(agent, body) is the application's own call into its agent client, for
    example a Pounce-served agent endpoint on loopback. The bridge passes only
    the two validated strings.
    """

    @bridge.operation(
        "agent.send",
        fields={"agent": Field(str, max_length=64), "body": Field(str, max_length=4_000)},
        redirect=redirect,
    )
    def _send(values: dict[str, Value]) -> Mapping[str, Any] | Awaitable[Mapping[str, Any]]:
        agent = str(values["agent"])
        if not _NAME.fullmatch(agent):
            raise ValueError("agent names are dotted lower_snake_case")
        return send(agent, str(values["body"]))


__all__ = [
    "MAX_BODY",
    "PREFIX",
    "BridgeError",
    "Field",
    "NativeBridge",
    "agent_operations",
    "attach",
    "bridge_for",
]
