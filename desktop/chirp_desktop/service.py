"""Attach to one loopback service, or start it, and give each client its own credential.

``connect`` writes a private descriptor (directory mode ``0700``, file mode
``0600``). A descriptor whose process is dead, or whose health proof fails, is
replaced. The replacement never sends the descriptor token to the old port.
Window clients each get an HttpOnly cookie. CLI and agent clients each get a
bearer token. The descriptor token is only for a process that called
``connect``.

Not in this module: native focus of an existing window, a frozen ``--service``
re-exec, idle shutdown, and Unix-socket peer credentials. The one-window
command still uses the server that stops when that window closes.
"""

from __future__ import annotations

import enum
import fcntl
import hmac
import json
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

from pounce import ASGIApp, Receive, Scope, Send, ServerConfig
from pounce.server import Server

VERSION = 1
STARTUP_TIMEOUT = 15.0
SHUTDOWN_TIMEOUT = 2.0
TICKET_TTL = 30.0
MAX_PENDING_TICKETS = 128
DESCRIPTOR = "service.json"
SERVICE_LOCK = "service.lock"
STARTUP_LOCK = "service-start.lock"
_COOKIE_PREFIX = "chirp_c_"
_APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_CLIENT_ID = re.compile(r"[0-9a-f]{16}")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
_KINDS = frozenset({"window", "cli", "agent"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_FETCH_SITE = frozenset({b"none", b"same-origin", b"same-site"})
_ONE_HEADER = frozenset(
    {
        b"host",
        b"origin",
        b"authorization",
        b"sec-fetch-site",
        b"cookie",
        b"content-type",
    }
)

__all__ = [
    "ClientCredential",
    "ClientRecord",
    "InstancePolicy",
    "LifetimePolicy",
    "Service",
    "ServiceError",
    "ServicePolicy",
    "connect",
    "redeem_ticket",
]


class ServiceError(RuntimeError):
    """The desktop service could not be reached or rejected a control request."""


class InstancePolicy(enum.StrEnum):
    """How a second launch treats the window that is already open."""

    SINGLE_WINDOW = "single_window"
    MULTI_WINDOW = "multi_window"


class LifetimePolicy(enum.StrEnum):
    """Whether the service stops when the last window client is gone."""

    QUIT_WITH_LAST_WINDOW = "quit_with_last_window"
    UNTIL_STOP = "until_stop"


@dataclass(frozen=True, slots=True)
class ServicePolicy:
    """The instance and lifetime choices for one app id.

    ``single_window`` is the default. A later ``connect`` then reports
    ``should_open_window`` false instead of opening another window. Focusing
    that window is a separate step. ``quit_with_last_window`` stops the service
    when the last window is released or revoked. ``until_stop`` keeps it until
    ``Service.close``.
    """

    instance: InstancePolicy = InstancePolicy.SINGLE_WINDOW
    lifetime: LifetimePolicy = LifetimePolicy.QUIT_WITH_LAST_WINDOW


@dataclass(frozen=True, slots=True)
class ClientRecord:
    """One live client, without its credential."""

    id: str
    kind: str
    label: str
    age_seconds: float


@dataclass(frozen=True, slots=True)
class ClientCredential:
    """Bearer credential redeemed by a CLI or agent client."""

    client_id: str
    kind: str
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Descriptor:
    port: int
    pid: int
    token: str = field(repr=False)
    app_id: str
    policy: ServicePolicy


@dataclass(frozen=True, slots=True)
class _Ticket:
    kind: str
    label: str
    expiry: float


@dataclass(frozen=True, slots=True)
class _Client:
    id: str
    kind: str
    label: str
    secret: str = field(repr=False)
    created: float


def connect(
    app_id: str,
    data_dir: Path | str,
    *,
    policy: ServicePolicy | None = None,
    app: ASGIApp | None = None,
) -> Service:
    """Attach to the healthy service for ``app_id``, or start one.

    ``app`` is required only when no healthy service exists. Two callers race
    to one process. Pass the same ``policy`` the running service was started
    with. The default is one window whose service stops when that window is
    released.
    """
    chosen = _policy(policy)
    if app is not None and not callable(app):
        raise TypeError("app must be an ASGI callable.")
    directory = _prepare_directory(Path(data_dir), app_id)
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        with _process_lock(directory, STARTUP_LOCK):
            current = _read_descriptor(directory, app_id)
            if current is not None and _healthy(current):
                _ensure_policy(current, chosen)
                return Service._from_descriptor(current)
            fd = _try_service_lock(directory)
            if fd is not None:
                return _become_owner(app, directory, app_id, chosen, fd)
        time.sleep(0.05)
    raise ServiceError("Desktop service did not become ready.")


def redeem_ticket(service_url: str, ticket: str) -> ClientCredential:
    """Redeem a single-use CLI or agent ticket for that client's bearer token.

    Window tickets are redeemed by opening ``Service.launch_url`` in the
    window. This function only talks to ``http://127.0.0.1``.
    """
    port = _loopback_port(service_url)
    if not isinstance(ticket, str) or TOKEN_PATTERN.fullmatch(ticket) is None:
        raise ValueError("ticket must be the value returned by issue_ticket.")
    status, body = _exchange(
        port,
        "POST",
        "/_chirp/redeem",
        body=json.dumps({"ticket": ticket}).encode("ascii"),
    )
    if status != 200:
        raise ServiceError(_failure("redeem the ticket", status, body))
    try:
        payload = json.loads(body)
        client_id = payload["client_id"]
        kind = payload["kind"]
        token = payload["token"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ServiceError("Desktop service returned an unreadable credential.") from exc
    if (
        not isinstance(client_id, str)
        or _CLIENT_ID.fullmatch(client_id) is None
        or kind not in {"cli", "agent"}
        or not isinstance(token, str)
        or TOKEN_PATTERN.fullmatch(token) is None
    ):
        raise ServiceError("Desktop service returned an unreadable credential.")
    return ClientCredential(client_id, kind, token)


class Service:
    """A handle on the shared loopback service.

    ``close`` stops the service for every client. ``release_client`` drops one
    window, CLI, or agent credential.
    """

    def __init__(self, descriptor: _Descriptor, owner: _Owner | None) -> None:
        self.app_id = descriptor.app_id
        self.pid = descriptor.pid
        self.policy = descriptor.policy
        self.owns_process = owner is not None
        self._port = descriptor.port
        self._token = descriptor.token
        self._owner = owner
        self._closed = False

    def __repr__(self) -> str:
        return (
            f"Service(app_id={self.app_id!r}, url={self.url!r}, pid={self.pid!r}, "
            f"owns_process={self.owns_process!r})"
        )

    @classmethod
    def _from_descriptor(cls, descriptor: _Descriptor, owner: _Owner | None = None) -> Service:
        return cls(descriptor, owner)

    @property
    def url(self) -> str:
        """Loopback origin of the service, without a path or credential."""
        return f"http://127.0.0.1:{self._port}"

    @property
    def should_open_window(self) -> bool:
        """False when a single-window service is already running.

        The caller should exit instead of opening a second window. This does
        not focus the existing window.
        """
        return self.policy.instance is InstancePolicy.MULTI_WINDOW or self.owns_process

    def issue_ticket(self, kind: str, label: str) -> str:
        """Return a single-use ticket for one window, CLI, or agent client."""
        if self._closed:
            raise ServiceError("Desktop service is closed.")
        if kind not in _KINDS:
            raise ValueError("kind must be window, cli, or agent.")
        if not _valid_label(label):
            raise ValueError("label must be 1-80 visible characters without surrounding space.")
        status, body = _exchange(
            self._port,
            "POST",
            "/_chirp/tickets",
            token=self._token,
            body=json.dumps({"kind": kind, "label": label}).encode(),
        )
        if status != 201:
            raise ServiceError(_failure("issue a ticket", status, body))
        try:
            ticket = body.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ServiceError("Desktop service issued an unreadable ticket.") from exc
        if TOKEN_PATTERN.fullmatch(ticket) is None:
            raise ServiceError("Desktop service issued an unreadable ticket.")
        return ticket

    def launch_url(self, ticket: str) -> str:
        """Return the one-time window URL for ``ticket``.

        Give it to ``open_window``. The window's cookie is set when that URL
        is opened, and the ticket cannot be used again.
        """
        if not isinstance(ticket, str) or TOKEN_PATTERN.fullmatch(ticket) is None:
            raise ValueError("ticket must be the value returned by issue_ticket.")
        return f"{self.url}/_chirp/launch/{ticket}"

    def clients(self) -> tuple[ClientRecord, ...]:
        """Return the live clients. Credentials are not included."""
        if self._closed:
            raise ServiceError("Desktop service is closed.")
        status, body = _exchange(self._port, "GET", "/_chirp/clients", token=self._token)
        if status != 200:
            raise ServiceError(_failure("list clients", status, body))
        try:
            payload = json.loads(body)
            rows = payload["clients"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ServiceError("Desktop service returned an unreadable client list.") from exc
        if not isinstance(rows, list):
            raise ServiceError("Desktop service returned an unreadable client list.")
        records: list[ClientRecord] = []
        for row in rows:
            record = _client_record(row)
            if record is None:
                raise ServiceError("Desktop service returned an unreadable client list.")
            records.append(record)
        return tuple(records)

    def revoke(self, client_id: str) -> None:
        """Drop one client's credential. Other clients stay signed in."""
        self._client_command(client_id, "revoke", "revoke the client")

    def release_client(self, client_id: str) -> None:
        """Drop one client because its window or session ended.

        On ``quit_with_last_window``, releasing or revoking the last window
        stops the service.
        """
        self._client_command(client_id, "release", "release the client")

    def close(self) -> None:
        """Stop the shared service. If this process started it, wait until it exits."""
        status = 0
        try:
            if not self._closed:
                self._closed = True
                status = _stop_status(self._port, self._token)
                if status not in {0, 202}:
                    raise ServiceError(f"Desktop service did not accept stop ({status}).")
        finally:
            if self._owner is not None:
                self._owner.join()

    def _client_command(self, client_id: str, action: str, phrase: str) -> None:
        if self._closed:
            raise ServiceError("Desktop service is closed.")
        if not isinstance(client_id, str) or _CLIENT_ID.fullmatch(client_id) is None:
            raise ValueError("client_id must be the id of a desktop client.")
        status, body = _exchange(
            self._port,
            "POST",
            f"/_chirp/clients/{client_id}/{action}",
            token=self._token,
        )
        if status != 204:
            raise ServiceError(_failure(phrase, status, body))


class _Owner:
    """The process that holds the service lock and runs Pounce."""

    def __init__(
        self,
        server: Server,
        fd: int,
        directory: Path,
        *,
        join_timeout: float,
    ) -> None:
        self.server = server
        self.directory = directory
        self.join_timeout = join_timeout
        self.failures: list[BaseException] = []
        self.stopped = threading.Event()
        self._fd = fd
        self._started = False
        self.thread = threading.Thread(
            target=self._run,
            name="chirp-desktop-service",
            daemon=False,
        )

    def start(self) -> None:
        self.thread.start()
        self._started = True

    def join(self) -> None:
        if not self._started:
            self._release_fd()
            return
        self.thread.join(self.join_timeout)
        if self.thread.is_alive():
            raise ServiceError("Desktop service did not stop.")
        if self.failures:
            raise ServiceError("Desktop service exited with an error.") from self.failures[0]

    def abort(self) -> None:
        if self._started:
            self.server.shutdown()
            self.join()
            return
        self._release_fd()

    def _run(self) -> None:
        try:
            self.server.run()
        except Exception as exc:  # the owner surfaces startup and shutdown failures
            self.failures.append(exc)
        finally:
            _discard(self.directory)
            self._release_fd()
            self.stopped.set()

    def _release_fd(self) -> None:
        fd = self._fd
        self._fd = -1
        if fd >= 0:
            os.close(fd)


class _ServiceGate:
    """ASGI gate for one loopback service.

    Client tables are mutated on the server event loop, and only between awaits.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        policy: ServicePolicy,
        publish: Callable[[int], None],
    ) -> None:
        self.app = app
        self.policy = policy
        self._publish = publish
        self._token = token
        self._token_bytes = token.encode("ascii")
        self._address: Callable[[], tuple[str, int] | None] | None = None
        self._shutdown: Callable[[], None] | None = None
        self.authority = ""
        self._authority = b""
        self._origin = b""
        self._tickets: dict[str, _Ticket] = {}
        self._clients: dict[str, _Client] = {}
        self.draining = False

    def bind(
        self,
        *,
        address: Callable[[], tuple[str, int] | None],
        shutdown: Callable[[], None],
    ) -> None:
        self._address = address
        self._shutdown = shutdown

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind == "pounce.worker.startup":
            await self._startup(scope, receive, send)
            return
        if kind == "pounce.worker.draining":
            self.draining = True
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if kind != "http":
            await self.app(scope, receive, send)
            return
        await self._http(scope, receive, send)

    async def _startup(self, scope: Scope, receive: Receive, send: Send) -> None:
        address = None if self._address is None else self._address()
        host = "" if address is None else address[0]
        port = 0 if address is None else address[1]
        if host != "127.0.0.1" or not _is_int(port) or not 0 < port <= 65535:
            raise RuntimeError("Desktop service is not bound to 127.0.0.1.")
        self.authority = f"127.0.0.1:{port}"
        self._authority = self.authority.encode("ascii")
        self._origin = b"http://" + self._authority
        await self.app(scope, receive, send)
        self._publish(port)

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.draining or not self.authority:
            await _reply(send, 403)
            return
        headers = _single_headers(scope)
        if headers is None or not _matching(headers.get(b"host"), self._authority):
            await _reply(send, 403)
            return
        fetch_site = headers.get(b"sec-fetch-site")
        if fetch_site is not None and fetch_site not in _FETCH_SITE:
            await _reply(send, 403)
            return
        origin = headers.get(b"origin")
        if origin is not None and not _matching(origin, self._origin):
            await _reply(send, 403)
            return
        method = scope["method"]
        browser = fetch_site is not None
        if method not in _SAFE_METHODS and browser and origin is None:
            await _reply(send, 403)
            return
        path = scope["path"]
        if path.startswith("/_chirp/"):
            await self._control(scope, receive, send, headers, browser, method, path)
            return
        await self._application(scope, receive, send, headers, browser)

    async def _control(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        headers: dict[bytes, bytes],
        browser: bool,
        method: str,
        path: str,
    ) -> None:
        if path == "/_chirp/health" and method == "GET" and not browser:
            challenge = scope.get("query_string", b"").decode("ascii", errors="replace")
            if TOKEN_PATTERN.fullmatch(challenge) is None:
                await _reply(send, 404)
                return
            await _reply(send, 200, _proof(self._token, challenge))
            return
        if path.startswith("/_chirp/launch/") and method == "GET":
            await self._launch(send, path.removeprefix("/_chirp/launch/"))
            return
        if browser or _has_window_cookie(headers):
            await _reply(send, 403)
            return
        admin = _admin(headers, self._token_bytes)
        if path == "/_chirp/tickets" and method == "POST" and admin:
            await self._issue(headers, receive, send)
            return
        if path == "/_chirp/redeem" and method == "POST":
            await self._redeem(headers, receive, send)
            return
        if path == "/_chirp/clients" and method == "GET" and admin:
            await self._list(send)
            return
        client_action = _client_action(path)
        if client_action is not None and method == "POST" and admin:
            await self._drop(send, client_action[0])
            return
        if path == "/_chirp/stop" and method == "POST" and admin:
            await _reply(send, 202)
            self._stop()
            return
        await _reply(send, 403)

    async def _application(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        headers: dict[bytes, bytes],
        browser: bool,
    ) -> None:
        jar = _cookies(headers)
        if jar is None:
            await _reply(send, 403)
            return
        pairs = _window_pairs(jar)
        presented = _bearer(headers)
        if browser:
            if b"authorization" in headers or not pairs:
                await _reply(send, 403)
                return
            client = self._match_window(pairs)
        else:
            if pairs or presented is None:
                await _reply(send, 403)
                return
            client = self._match_bearer(presented)
        if client is None:
            await _reply(send, 403)
            return
        scope["chirp.client"] = {"id": client.id, "kind": client.kind, "label": client.label}
        await self.app(scope, receive, send)

    async def _issue(self, headers: dict[bytes, bytes], receive: Receive, send: Send) -> None:
        payload = await _json_object(headers, receive)
        if payload is None:
            await _reply(send, 400, b"Send a JSON kind and label.")
            return
        kind = payload.get("kind")
        label = payload.get("label")
        if not isinstance(kind, str) or kind not in _KINDS or not isinstance(label, str):
            await _reply(send, 400, b"Send a JSON kind and label.")
            return
        if not _valid_label(label):
            await _reply(send, 400, b"Send a JSON kind and label.")
            return
        self._prune()
        if len(self._tickets) >= MAX_PENDING_TICKETS:
            await _reply(send, 429, b"Too many pending tickets.")
            return
        if (
            kind == "window"
            and self.policy.instance is InstancePolicy.SINGLE_WINDOW
            and self._window_open()
        ):
            await _reply(send, 409, b"This single-window service already has a window.")
            return
        ticket = _new_token()
        self._tickets[ticket] = _Ticket(kind, label, time.monotonic() + TICKET_TTL)
        await _reply(send, 201, ticket.encode("ascii"))

    async def _launch(self, send: Send, ticket: str) -> None:
        client = self._take_ticket(ticket, "window")
        if client is None:
            await _reply(send, 403)
            return
        cookie = f"{_COOKIE_PREFIX}{client.id}={client.secret}; HttpOnly; Path=/; SameSite=Strict"
        await _reply(
            send,
            303,
            extra=(
                (b"location", b"/"),
                (b"set-cookie", cookie.encode("ascii")),
            ),
        )

    async def _redeem(self, headers: dict[bytes, bytes], receive: Receive, send: Send) -> None:
        payload = await _json_object(headers, receive)
        ticket = "" if payload is None else payload.get("ticket")
        if not isinstance(ticket, str):
            await _reply(send, 400, b"Send the ticket as JSON.")
            return
        client = self._take_ticket(ticket, "cli", "agent")
        if client is None:
            await _reply(send, 403)
            return
        body = json.dumps(
            {"client_id": client.id, "kind": client.kind, "token": client.secret},
            separators=(",", ":"),
        ).encode("ascii")
        await _reply(send, 200, body, content_type=b"application/json")

    async def _list(self, send: Send) -> None:
        now = time.monotonic()
        rows = [
            {
                "id": client.id,
                "kind": client.kind,
                "label": client.label,
                "age_seconds": max(0.0, now - client.created),
            }
            for client in sorted(self._clients.values(), key=lambda item: (item.created, item.id))
        ]
        await _reply(
            send,
            200,
            json.dumps({"clients": rows}, separators=(",", ":")).encode(),
            content_type=b"application/json",
        )

    async def _drop(self, send: Send, client_id: str) -> None:
        client = self._clients.pop(client_id, None)
        if client is None:
            await _reply(send, 404, b"Unknown client.")
            return
        stop = (
            client.kind == "window"
            and self.policy.lifetime is LifetimePolicy.QUIT_WITH_LAST_WINDOW
            and not self._window_open()
        )
        await _reply(send, 204)
        if stop:
            self._stop()

    def _take_ticket(self, ticket: str, *kinds: str) -> _Client | None:
        self._prune()
        found = self._tickets.pop(ticket, None)
        if found is None or found.kind not in kinds:
            return None
        return self._add_client(found.kind, found.label)

    def _add_client(self, kind: str, label: str) -> _Client:
        client_id = secrets.token_hex(8)
        while client_id in self._clients:
            client_id = secrets.token_hex(8)
        client = _Client(client_id, kind, label, _new_token(), time.monotonic())
        self._clients[client_id] = client
        return client

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [key for key, ticket in self._tickets.items() if ticket.expiry <= now]
        for key in expired:
            del self._tickets[key]

    def _window_open(self) -> bool:
        now = time.monotonic()
        if any(client.kind == "window" for client in self._clients.values()):
            return True
        return any(
            ticket.kind == "window" and ticket.expiry > now for ticket in self._tickets.values()
        )

    def _match_window(self, pairs: list[tuple[str, str]]) -> _Client | None:
        for client_id, value in pairs:
            client = self._clients.get(client_id)
            if client is None or client.kind != "window":
                continue
            if hmac.compare_digest(value.encode("latin-1"), client.secret.encode("ascii")):
                return client
        return None

    def _match_bearer(self, presented: bytes) -> _Client | None:
        for client in self._clients.values():
            if client.kind == "window":
                continue
            if hmac.compare_digest(presented, client.secret.encode("ascii")):
                return client
        return None

    def _stop(self) -> None:
        self.draining = True
        if self._shutdown is not None:
            self._shutdown()


def _become_owner(
    app: ASGIApp | None,
    directory: Path,
    app_id: str,
    policy: ServicePolicy,
    fd: int,
) -> Service:
    owner: _Owner | None = None
    release_fd = fd
    try:
        current = _read_descriptor(directory, app_id)
        if current is not None and _healthy(current):
            _ensure_policy(current, policy)
            return Service._from_descriptor(current)
        if app is None:
            raise ServiceError(
                "No healthy desktop service is running. Pass the ASGI app to start one."
            )
        _discard(directory)
        token = _new_token()

        def publish(port: int) -> None:
            _publish(
                directory,
                _Descriptor(port, os.getpid(), token, app_id, policy),
            )

        gate = _ServiceGate(app, token=token, policy=policy, publish=publish)
        server = Server(
            ServerConfig(
                host="127.0.0.1",
                port=0,
                workers=1,
                worker_mode="async",
                worker_startup_failure="shutdown",
                shutdown_timeout=SHUTDOWN_TIMEOUT,
                max_request_size=_max_request_size(app),
                # The launch URL carries a single-use ticket. Leave it out of access logs.
                access_log=False,
                log_level="warning",
                http2_enabled=False,
            ),
            gate,
        )
        gate.bind(address=lambda: server.bound_addr, shutdown=server.shutdown)
        owner = _Owner(
            server,
            release_fd,
            directory,
            join_timeout=SHUTDOWN_TIMEOUT + 1,
        )
        release_fd = -1
        try:
            owner.start()
            found = _wait_ready(owner, server, directory, app_id, token)
        except Exception:
            owner.abort()
            owner = None
            raise
        service = Service._from_descriptor(found, owner)
        owner = None
        return service
    finally:
        if release_fd >= 0:
            os.close(release_fd)
        if owner is not None:
            owner.abort()


def _wait_ready(
    owner: _Owner,
    server: Server,
    directory: Path,
    app_id: str,
    token: str,
) -> _Descriptor:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    token_bytes = token.encode("ascii")
    while time.monotonic() < deadline:
        if owner.stopped.is_set():
            cause = owner.failures[0] if owner.failures else None
            raise ServiceError("Desktop service exited during startup.") from cause
        found = _read_descriptor(directory, app_id)
        address = server.bound_addr
        if (
            found is not None
            and address is not None
            and found.pid == os.getpid()
            and found.port == address[1]
            and hmac.compare_digest(found.token.encode("ascii"), token_bytes)
            and _healthy(found)
        ):
            return found
        time.sleep(0.02)
    raise ServiceError("Desktop service did not become ready.")


def _prepare_directory(data_dir: Path, app_id: str) -> Path:
    if _APP_ID.fullmatch(app_id) is None:
        raise ValueError(
            "app_id must be 1-64 characters of letters, digits, '.', '_' or '-', "
            "and start with a letter or digit."
        )
    root = data_dir if data_dir.is_absolute() else Path.cwd() / data_dir
    if root.is_symlink():
        raise ServiceError("The desktop data directory must not be a symlink.")
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise ServiceError(f"Could not create the desktop data directory {root}.") from exc
    parent = root.stat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != os.getuid()
        or stat.S_IMODE(parent.st_mode) & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        raise ServiceError(
            f"Refusing to store desktop service credentials where others can write ({root})."
        )
    service_dir = root / app_id
    if service_dir.is_symlink():
        raise ServiceError("The desktop service directory must not be a symlink.")
    service_dir.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(service_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o700)
        info = os.fstat(fd)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ServiceError(f"Desktop service needs an owner-only directory at {service_dir}.")
    finally:
        os.close(fd)
    return service_dir


@contextmanager
def _process_lock(directory: Path, name: str) -> Iterator[None]:
    fd = _owned_fd(directory / name, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _try_service_lock(directory: Path) -> int | None:
    fd = _owned_fd(directory / SERVICE_LOCK, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _owned_fd(path: Path, flags: int) -> int:
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise ServiceError(
            f"Desktop service could not open a private file at {path.name}."
        ) from exc
    try:
        os.fchmod(fd, 0o600)
        private = _private_regular(os.fstat(fd))
    except Exception:
        os.close(fd)
        raise
    if not private:
        os.close(fd)
        raise ServiceError(f"Desktop service needs a private file at {path.name}.")
    return fd


def _publish(directory: Path, descriptor: _Descriptor) -> None:
    raw = json.dumps(
        {
            "version": VERSION,
            "port": descriptor.port,
            "pid": descriptor.pid,
            "token": descriptor.token,
            "app_id": descriptor.app_id,
            "instance": descriptor.policy.instance.value,
            "lifetime": descriptor.policy.lifetime.value,
        },
        separators=(",", ":"),
    ).encode("ascii")
    temporary = directory / f".service-{secrets.token_hex(8)}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        _write_all(fd, raw)
        os.fsync(fd)
    except Exception:
        os.close(fd)
        temporary.unlink(missing_ok=True)
        raise
    os.close(fd)
    final = directory / DESCRIPTOR
    try:
        os.replace(temporary, final)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    fd = os.open(final, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o600)
        if not _private_regular(os.fstat(fd)):
            raise ServiceError("Desktop service descriptor was not private.")
    finally:
        os.close(fd)
    dirfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(dirfd)
    finally:
        os.close(dirfd)


def _read_descriptor(directory: Path, app_id: str) -> _Descriptor | None:
    try:
        fd = os.open(directory / DESCRIPTOR, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "r", encoding="ascii") as handle:
        if not _private_regular(os.fstat(handle.fileno())):
            return None
        raw = handle.read(4097)
    if len(raw) > 4096:
        return None
    try:
        value = json.loads(raw)
        version = value["version"]
        port = value["port"]
        pid = value["pid"]
        token = value["token"]
        found_app = value["app_id"]
        policy = ServicePolicy(
            instance=InstancePolicy(value["instance"]),
            lifetime=LifetimePolicy(value["lifetime"]),
        )
    except json.JSONDecodeError, KeyError, TypeError, ValueError:
        return None
    if (
        not _is_int(version)
        or version != VERSION
        or not _is_int(port)
        or not 0 < port <= 65535
        or not _is_int(pid)
        or pid <= 0
        or not isinstance(token, str)
        or TOKEN_PATTERN.fullmatch(token) is None
        or found_app != app_id
    ):
        return None
    return _Descriptor(port, pid, token, app_id, policy)


def _discard(directory: Path) -> None:
    with suppress(FileNotFoundError):
        (directory / DESCRIPTOR).unlink()


def _healthy(descriptor: _Descriptor) -> bool:
    # A dead pid's port may already belong to someone else. Do not connect, and
    # do not signal the recorded pid: it may have been reused by another process.
    if not _pid_alive(descriptor.pid):
        return False
    challenge = _new_token()
    try:
        status, body = _exchange(
            descriptor.port,
            "GET",
            f"/_chirp/health?{challenge}",
            timeout=1,
        )
    except ServiceError:
        return False
    return status == 200 and hmac.compare_digest(body, _proof(descriptor.token, challenge))


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _ensure_policy(descriptor: _Descriptor, policy: ServicePolicy) -> None:
    if descriptor.policy != policy:
        running = descriptor.policy
        raise ServiceError(
            f"Desktop service for {descriptor.app_id} is already running as "
            f"{running.instance.value}/{running.lifetime.value}."
        )


def _policy(policy: ServicePolicy | None) -> ServicePolicy:
    if policy is None:
        return ServicePolicy()
    if not isinstance(policy, ServicePolicy):
        raise TypeError("policy must be a ServicePolicy.")
    return policy


def _exchange(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: bytes | None = None,
    timeout: float = 2.0,
) -> tuple[int, bytes]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(65_536)
        finally:
            connection.close()
    except (OSError, HTTPException) as exc:
        raise ServiceError("Could not reach the desktop service.") from exc


def _stop_status(port: int, token: str) -> int:
    try:
        status, _body = _exchange(port, "POST", "/_chirp/stop", token=token)
    except ServiceError as exc:
        if isinstance(exc.__cause__, (OSError, HTTPException)):
            return 0
        raise
    return status


def _loopback_port(url: str) -> int:
    if not isinstance(url, str) or url != url.strip():
        raise ValueError("Redeem desktop tickets only against the loopback service URL.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Redeem desktop tickets only against the loopback service URL.") from exc
    if (
        parts.scheme != "http"
        or parts.hostname != "127.0.0.1"
        or port is None
        or parts.username is not None
        or parts.password is not None
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Redeem desktop tickets only against the loopback service URL.")
    return port


def _max_request_size(app: ASGIApp) -> int:
    config = getattr(app, "config", None)
    limit = getattr(config, "max_request_body_size", None)
    if type(limit) is int and limit > 0:
        return limit
    return 1_048_576


def _new_token() -> str:
    token = secrets.token_urlsafe(32)
    if TOKEN_PATTERN.fullmatch(token) is None:
        raise ServiceError("Could not mint a desktop service credential.")
    return token


def _proof(token: str, challenge: str) -> bytes:
    return (
        hmac.digest(
            token.encode("ascii"),
            # Stable MAC domain. Independent of the product command name.
            f"chirp-desktop/{VERSION}/{challenge}".encode("ascii"),
            "sha256",
        )
        .hex()
        .encode("ascii")
    )


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_label(label: object) -> bool:
    if not isinstance(label, str) or not label or label != label.strip() or len(label) > 80:
        return False
    return all(ord(char) >= 32 and ord(char) != 127 for char in label)


def _client_record(row: object) -> ClientRecord | None:
    if not isinstance(row, dict):
        return None
    client_id = row.get("id")
    kind = row.get("kind")
    label = row.get("label")
    age = row.get("age_seconds")
    if (
        not isinstance(client_id, str)
        or _CLIENT_ID.fullmatch(client_id) is None
        or not isinstance(kind, str)
        or kind not in _KINDS
        or not isinstance(label, str)
        or not _valid_label(label)
        or isinstance(age, bool)
        or not isinstance(age, int | float)
        or age < 0
    ):
        return None
    return ClientRecord(client_id, kind, label, float(age))


def _failure(action: str, status: int, body: bytes) -> str:
    detail = body.decode("utf-8", errors="replace").strip()
    if detail and len(detail) <= 200 and all(ord(char) >= 32 for char in detail):
        return f"Desktop service could not {action} ({status}). {detail}"
    return f"Desktop service could not {action} ({status})."


def _private_regular(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) & 0o077 == 0
        and info.st_nlink == 1
    )


def _write_all(fd: int, raw: bytes) -> None:
    view = memoryview(raw)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise ServiceError("Could not write the desktop service descriptor.")
        view = view[written:]


def _single_headers(scope: Scope) -> dict[bytes, bytes] | None:
    found: dict[bytes, bytes] = {}
    for name, value in scope["headers"]:
        key = name.lower()
        if key in found and key in _ONE_HEADER:
            return None
        found[key] = value
    return found


def _matching(presented: bytes | None, expected: bytes) -> bool:
    return presented is not None and hmac.compare_digest(presented, expected)


def _bearer(headers: dict[bytes, bytes]) -> bytes | None:
    value = headers.get(b"authorization")
    if value is None or value[:7].lower() != b"bearer ":
        return None
    token = value[7:]
    if not token or any(byte in {9, 10, 13, 32} for byte in token):
        return None
    return token


def _admin(headers: dict[bytes, bytes], token: bytes) -> bool:
    presented = _bearer(headers)
    return presented is not None and hmac.compare_digest(presented, token)


def _cookies(headers: dict[bytes, bytes]) -> SimpleCookie[str] | None:
    raw = headers.get(b"cookie")
    if raw is None:
        return SimpleCookie()
    jar: SimpleCookie[str] = SimpleCookie()
    try:
        jar.load(raw.decode("latin-1"))
    except CookieError:
        return None
    return jar


def _window_pairs(jar: SimpleCookie[str]) -> list[tuple[str, str]]:
    return [
        (key.removeprefix(_COOKIE_PREFIX), morsel.value)
        for key, morsel in jar.items()
        if key.startswith(_COOKIE_PREFIX)
    ]


def _has_window_cookie(headers: dict[bytes, bytes]) -> bool:
    jar = _cookies(headers)
    if jar is None:
        return True
    return bool(_window_pairs(jar))


def _client_action(path: str) -> tuple[str, str] | None:
    prefix = "/_chirp/clients/"
    if not path.startswith(prefix):
        return None
    client_id, separator, action = path.removeprefix(prefix).partition("/")
    if separator != "/" or action not in {"revoke", "release"}:
        return None
    if _CLIENT_ID.fullmatch(client_id) is None:
        return None
    return client_id, action


async def _json_object(headers: dict[bytes, bytes], receive: Receive) -> dict[str, object] | None:
    content_type = headers.get(b"content-type", b"")
    if content_type.split(b";", 1)[0].strip().lower() != b"application/json":
        return None
    raw = await _read_limited(receive)
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


async def _read_limited(receive: Receive, limit: int = 4096) -> bytes | None:
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return None
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


async def _reply(
    send: Send,
    status: int,
    body: bytes = b"",
    *,
    content_type: bytes = b"text/plain",
    extra: tuple[tuple[bytes, bytes], ...] = (),
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"cache-control", b"no-store"),
                (b"referrer-policy", b"no-referrer"),
                (b"x-content-type-options", b"nosniff"),
                (b"content-type", content_type),
                (b"content-length", str(len(body)).encode("ascii")),
                *extra,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
