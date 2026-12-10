"""One loopback service, per-client credentials, and a private descriptor."""

from __future__ import annotations

import json
import os
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from chirp_desktop.service import (
    ClientCredential,
    InstancePolicy,
    LifetimePolicy,
    Service,
    ServiceError,
    ServicePolicy,
    _ServiceGate,
    connect,
    redeem_ticket,
)

SHARED = ServicePolicy(
    instance=InstancePolicy.MULTI_WINDOW,
    lifetime=LifetimePolicy.UNTIL_STOP,
)
QUIT = ServicePolicy(
    instance=InstancePolicy.MULTI_WINDOW,
    lifetime=LifetimePolicy.QUIT_WITH_LAST_WINDOW,
)


async def probe_app(scope, receive, send) -> None:
    if scope["type"] != "http":
        return
    while True:
        message = await receive()
        if message["type"] != "http.request" or not message.get("more_body", False):
            break
    client = scope.get("chirp.client") or {}
    body = json.dumps(
        {"id": client.get("id"), "kind": client.get("kind"), "label": client.get("label")}
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


@contextmanager
def shared_service(
    tmp_path: Path,
    policy: ServicePolicy | None = None,
) -> Iterator[Service]:
    service = connect("demo", tmp_path, app=probe_app, policy=SHARED if policy is None else policy)
    try:
        yield service
    finally:
        service.close()


def port_of(service: Service) -> int:
    port = urlsplit(service.url).port
    assert port is not None
    return port


def request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        return (
            response.status,
            {key.lower(): value for key, value in response.getheaders()},
            payload,
        )
    finally:
        connection.close()


def call_app(
    service: Service,
    *,
    cookie: str | None = None,
    bearer: str | None = None,
    method: str = "GET",
    origin: str | None = None,
    fetch: str | None = None,
    host: str | None = None,
    body: bytes | None = None,
) -> tuple[int, bytes]:
    headers: dict[str, str] = {}
    if cookie is not None:
        headers["Cookie"] = cookie
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    if origin is not None:
        headers["Origin"] = origin
    if fetch is not None:
        headers["Sec-Fetch-Site"] = fetch
    if host is not None:
        headers["Host"] = host
    if body is not None:
        headers["Content-Type"] = "application/json"
    status, _headers, payload = request(port_of(service), method, "/", headers=headers, body=body)
    return status, payload


def redeem_window(service: Service, label: str) -> tuple[str, str, str]:
    ticket = service.issue_ticket("window", label)
    path = urlsplit(service.launch_url(ticket)).path
    status, headers, _body = request(port_of(service), "GET", path)
    assert status == 303
    set_cookie = headers["set-cookie"]
    pair = set_cookie.split(";", 1)[0]
    name, value = pair.split("=", 1)
    assert name.startswith("chirp_c_")
    lowered = set_cookie.lower()
    assert "httponly" in lowered
    assert "samesite=strict" in lowered
    assert "domain=" not in lowered
    assert value != ticket
    return name.removeprefix("chirp_c_"), pair, value


def redeem_bearer(service: Service, kind: str, label: str) -> tuple[str, ClientCredential]:
    ticket = service.issue_ticket(kind, label)
    credential = redeem_ticket(service.url, ticket)
    assert credential.kind == kind
    assert credential.token != ticket
    return ticket, credential


def write_descriptor(
    directory: Path,
    *,
    port: int,
    pid: int,
    token: str | None = None,
) -> str:
    directory.mkdir(mode=0o700, exist_ok=True)
    secret = secrets.token_urlsafe(32) if token is None else token
    payload = json.dumps(
        {
            "version": 1,
            "port": port,
            "pid": pid,
            "token": secret,
            "app_id": "demo",
            "instance": "multi_window",
            "lifetime": "until_stop",
        },
        separators=(",", ":"),
    ).encode("ascii")
    fd = os.open(directory / "service.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)
    return secret


@contextmanager
def recording_server() -> Iterator[tuple[int, list[tuple[str, str | None]]]]:
    seen: list[tuple[str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._record()

        def do_POST(self) -> None:
            self._record()

        def _record(self) -> None:
            seen.append((self.command, self.headers.get("Authorization")))
            body = b"nope"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1]), seen
    finally:
        server.shutdown()
        thread.join(2)
        server.server_close()


def client_view(payload: bytes) -> dict[str, str]:
    body = json.loads(payload)
    assert set(body) == {"id", "kind", "label"}
    return body


@pytest.mark.issue(1112)
class TestAttachOrStart:
    def test_two_windows_and_cli_attach_and_revoke_is_isolated(self, tmp_path: Path) -> None:
        with shared_service(tmp_path) as service:
            attached = connect("demo", tmp_path, app=probe_app, policy=SHARED)
            assert service.url.startswith("http://127.0.0.1:")
            assert attached.url == service.url
            assert attached.pid == service.pid == os.getpid()
            assert service.owns_process
            assert not attached.owns_process
            assert attached.should_open_window

            window_a, cookie_a, secret_a = redeem_window(service, "Editor")
            window_b, cookie_b, secret_b = redeem_window(service, "Preview")
            _ticket, cli = redeem_bearer(service, "cli", "watch")
            _agent_ticket, agent = redeem_bearer(service, "agent", "helper")
            assert secret_a != secret_b
            assert len({window_a, window_b, cli.client_id, agent.client_id}) == 4

            def shown(status: int, payload: bytes, client_id: str, kind: str) -> None:
                assert status == 200
                body = client_view(payload)
                assert body["id"] == client_id
                assert body["kind"] == kind
                assert secret_a not in payload.decode()
                assert cli.token not in payload.decode()

            shown(*call_app(service, cookie=cookie_a, fetch="same-origin"), window_a, "window")
            shown(*call_app(service, cookie=cookie_b, fetch="same-origin"), window_b, "window")
            shown(*call_app(service, bearer=cli.token), cli.client_id, "cli")
            shown(*call_app(service, bearer=agent.token), agent.client_id, "agent")

            service.revoke(cli.client_id)
            assert call_app(service, bearer=cli.token)[0] == 403
            shown(*call_app(service, cookie=cookie_a, fetch="same-origin"), window_a, "window")
            shown(*call_app(service, cookie=cookie_b, fetch="same-origin"), window_b, "window")
            shown(*call_app(service, bearer=agent.token), agent.client_id, "agent")

            service.release_client(window_a)
            assert call_app(service, cookie=cookie_a, fetch="same-origin")[0] == 403
            shown(*call_app(service, cookie=cookie_b, fetch="same-origin"), window_b, "window")
            shown(*call_app(service, bearer=agent.token), agent.client_id, "agent")
            listed = {item.id: item for item in service.clients()}
            assert set(listed) == {window_b, agent.client_id}
            assert listed[window_b].label == "Preview"
            assert listed[window_b].kind == "window"
            assert listed[window_b].age_seconds >= 0
            assert service.clients()  # the service stayed up after one window closed

    def test_browser_and_cli_credentials_are_not_interchangeable(self, tmp_path: Path) -> None:
        with shared_service(tmp_path) as service:
            window_id, cookie, window_secret = redeem_window(service, "Editor")
            _ticket, cli = redeem_bearer(service, "cli", "watch")
            saved = json.loads((tmp_path / "demo" / "service.json").read_text(encoding="ascii"))
            assert saved["token"] not in {window_secret, cli.token}
            assert call_app(service, bearer=saved["token"])[0] == 403
            assert call_app(service, bearer=window_secret)[0] == 403
            assert (
                call_app(
                    service,
                    cookie=f"chirp_c_{cli.client_id}={cli.token}",
                    fetch="same-origin",
                )[0]
                == 403
            )
            assert call_app(service, cookie=cookie, bearer=cli.token, fetch="same-origin")[0] == 403
            assert call_app(service, cookie=cookie, bearer=cli.token)[0] == 403
            status, _headers, _body = request(
                port_of(service),
                "POST",
                "/_chirp/stop",
                headers={"Authorization": f"Bearer {cli.token}"},
            )
            assert status == 403
            assert call_app(service, cookie=cookie, fetch="same-origin")[0] == 200
            assert call_app(service, bearer=cli.token)[0] == 200
            assert window_id not in saved["token"]

    def test_transport_rejects_bad_host_origin_and_fetch_site(self, tmp_path: Path) -> None:
        with shared_service(tmp_path) as service:
            _window_id, cookie, _secret = redeem_window(service, "Editor")
            _ticket, cli = redeem_bearer(service, "cli", "watch")
            port = port_of(service)
            origin = service.url

            assert call_app(service, cookie=cookie, fetch="same-origin", host="evil.test")[0] == 403
            assert (
                call_app(service, cookie=cookie, fetch="same-origin", host=f"localhost:{port}")[0]
                == 403
            )
            assert call_app(service, cookie=cookie, fetch="cross-site")[0] == 403
            assert (
                call_app(service, cookie=cookie, fetch="same-origin", origin="http://evil.example")[
                    0
                ]
                == 403
            )
            assert (
                call_app(
                    service,
                    method="POST",
                    cookie=cookie,
                    fetch="same-origin",
                    origin="http://evil.example",
                    body=b"{}",
                )[0]
                == 403
            )
            assert (
                call_app(service, method="POST", cookie=cookie, fetch="same-origin", body=b"{}")[0]
                == 403
            )
            assert (
                call_app(
                    service,
                    method="POST",
                    cookie=cookie,
                    fetch="same-origin",
                    origin=origin,
                    body=b"{}",
                )[0]
                == 200
            )
            assert call_app(service, method="POST", bearer=cli.token, body=b"{}")[0] == 200
            assert (
                call_app(
                    service,
                    method="POST",
                    bearer=cli.token,
                    origin="http://evil.example",
                    body=b"{}",
                )[0]
                == 403
            )
            status, _headers, _body = request(
                port,
                "GET",
                "/_chirp/health?" + ("a" * 43),
                headers={"Sec-Fetch-Site": "cross-site"},
            )
            assert status == 403
            assert call_app(service, cookie=cookie, fetch="same-origin")[0] == 200
            assert call_app(service, bearer=cli.token)[0] == 200

            with socket_request(port) as raw:
                assert raw.startswith((b"HTTP/1.1 400", b"HTTP/1.1 403"))

    def test_tickets_are_single_use_kind_specific_and_capped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with shared_service(tmp_path) as service:
            ticket = service.issue_ticket("window", "Editor")
            path = urlsplit(service.launch_url(ticket)).path
            status, _headers, _body = request(
                port_of(service),
                "GET",
                path,
                headers={"Sec-Fetch-Site": "cross-site"},
            )
            assert status == 403
            status, headers, _body = request(port_of(service), "GET", path)
            assert status == 303
            assert "set-cookie" in headers
            status, _headers, _body = request(port_of(service), "GET", path)
            assert status == 403

            cli_ticket = service.issue_ticket("cli", "watch")
            path = urlsplit(service.launch_url(cli_ticket)).path
            status, _headers, _body = request(port_of(service), "GET", path)
            assert status == 403
            with pytest.raises(ServiceError, match="403"):
                redeem_ticket(service.url, cli_ticket)

        monkeypatch.setattr("chirp_desktop.service.TICKET_TTL", -1.0)
        with shared_service(tmp_path) as service:
            expired = service.issue_ticket("agent", "soon")
            with pytest.raises(ServiceError, match="403"):
                redeem_ticket(service.url, expired)

        monkeypatch.setattr("chirp_desktop.service.TICKET_TTL", 30.0)
        monkeypatch.setattr("chirp_desktop.service.MAX_PENDING_TICKETS", 1)
        with shared_service(tmp_path) as service:
            held = service.issue_ticket("cli", "one")
            with pytest.raises(ServiceError, match="429"):
                service.issue_ticket("agent", "two")
            redeem_ticket(service.url, held)
            assert redeem_bearer(service, "agent", "two")[1].kind == "agent"

    def test_single_window_policy_refuses_a_second_window(self, tmp_path: Path) -> None:
        with shared_service(tmp_path, ServicePolicy()) as service:
            assert service.should_open_window
            first = service.issue_ticket("window", "Main")
            with pytest.raises(ServiceError, match="already has a window"):
                service.issue_ticket("window", "Other")
            status, _headers, _body = request(
                port_of(service), "GET", urlsplit(service.launch_url(first)).path
            )
            assert status == 303
            with pytest.raises(ServiceError, match="already has a window"):
                service.issue_ticket("window", "Other")
            redeem_bearer(service, "cli", "watch")

            attached = connect("demo", tmp_path, app=probe_app, policy=ServicePolicy())
            assert not attached.owns_process
            assert not attached.should_open_window
            assert attached.url == service.url
            assert attached.pid == service.pid
            with pytest.raises(ServiceError, match="single_window/quit_with_last_window"):
                connect("demo", tmp_path, app=probe_app, policy=SHARED)

    def test_quit_with_last_window_stops_after_the_final_release(self, tmp_path: Path) -> None:
        with shared_service(tmp_path, QUIT) as service:
            window_a, cookie_a, _secret_a = redeem_window(service, "Editor")
            window_b, cookie_b, _secret_b = redeem_window(service, "Preview")
            _ticket, cli = redeem_bearer(service, "cli", "watch")
            service.release_client(window_a)
            assert call_app(service, cookie=cookie_a, fetch="same-origin")[0] == 403
            assert call_app(service, cookie=cookie_b, fetch="same-origin")[0] == 200
            assert call_app(service, bearer=cli.token)[0] == 200
            service.release_client(window_b)
            descriptor = tmp_path / "demo" / "service.json"
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and descriptor.exists():
                time.sleep(0.02)
            assert not descriptor.exists()
            with pytest.raises(ServiceError, match="reach"):
                service.clients()

    def test_dead_descriptor_is_replaced_without_contacting_its_port(self, tmp_path: Path) -> None:
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        process.kill()
        process.wait(timeout=5)
        with pytest.raises(ProcessLookupError):
            os.kill(process.pid, 0)
        with recording_server() as (port, seen):
            write_descriptor(tmp_path / "demo", port=port, pid=process.pid)
            with shared_service(tmp_path) as service:
                assert seen == []
                assert urlsplit(service.url).port != port
                assert service.clients() == ()

    def test_replaced_service_receives_no_credential(self, tmp_path: Path) -> None:
        stale = secrets.token_urlsafe(32)
        with recording_server() as (port, seen):
            write_descriptor(tmp_path / "demo", port=port, pid=os.getpid(), token=stale)
            with shared_service(tmp_path) as service:
                assert seen
                assert {authorization for _command, authorization in seen} == {None}
                assert all(command == "GET" for command, _authorization in seen)
                assert urlsplit(service.url).port != port
                saved = json.loads((tmp_path / "demo" / "service.json").read_text(encoding="ascii"))
                assert saved["token"] != stale
                assert saved["pid"] == os.getpid()
                status, _headers, body = request(port, "GET", "/")
                assert status == 200
                assert body == b"nope"
                assert service.clients() == ()

    def test_concurrent_connect_starts_a_single_service(self, tmp_path: Path) -> None:
        starts = 0
        started = threading.Lock()

        async def app(scope, receive, send) -> None:
            nonlocal starts
            if scope["type"] == "pounce.worker.startup":
                with started:
                    starts += 1
                return
            if scope["type"] != "http":
                return
            while True:
                message = await receive()
                if message["type"] != "http.request" or not message.get("more_body", False):
                    break
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        barrier = threading.Barrier(2)
        found: list[Service] = []
        errors: list[BaseException] = []

        def launch() -> None:
            try:
                barrier.wait(5)
                found.append(connect("demo", tmp_path, app=app, policy=SHARED))
            except BaseException as exc:  # the test reports every racer, including the barrier
                errors.append(exc)

        threads = [threading.Thread(target=launch) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        try:
            assert errors == []
            assert all(not thread.is_alive() for thread in threads)
            assert len(found) == 2
            assert found[0].url == found[1].url
            assert found[0].pid == found[1].pid == os.getpid()
            assert sum(item.owns_process for item in found) == 1
            assert starts == 1
        finally:
            for item in sorted(found, key=lambda item: item.owns_process, reverse=True):
                item.close()

    def test_descriptor_stays_owner_only_under_a_permissive_umask(self, tmp_path: Path) -> None:
        previous = os.umask(0)
        try:
            with shared_service(tmp_path) as service:
                directory = tmp_path / "demo"
                assert stat.S_IMODE(directory.stat().st_mode) == 0o700
                for name in ("service.json", "service.lock", "service-start.lock"):
                    info = (directory / name).stat()
                    assert stat.S_ISREG(info.st_mode)
                    assert stat.S_IMODE(info.st_mode) == 0o600
                saved = json.loads((directory / "service.json").read_text(encoding="ascii"))
                assert saved["pid"] == service.pid
                assert saved["port"] == port_of(service)
                assert "token" in saved
        finally:
            os.umask(previous)

    def test_loose_or_linked_descriptor_is_not_trusted(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside.json"
        outside.write_text("not-a-service", encoding="ascii")
        outside.chmod(0o644)
        directory = tmp_path / "demo"
        directory.mkdir()
        (directory / "service.json").symlink_to(outside)
        with shared_service(tmp_path) as service:
            descriptor = directory / "service.json"
            assert descriptor.is_file()
            assert not descriptor.is_symlink()
            assert stat.S_IMODE(descriptor.stat().st_mode) == 0o600
            assert outside.read_text(encoding="ascii") == "not-a-service"
            assert service.clients() == ()

        loose = tmp_path / "loose"
        loose.mkdir()
        secret = write_descriptor(loose / "demo", port=9, pid=os.getpid())
        os.chmod(loose / "demo" / "service.json", 0o644)
        with shared_service(loose) as service:
            saved = json.loads((loose / "demo" / "service.json").read_text(encoding="ascii"))
            assert stat.S_IMODE((loose / "demo" / "service.json").stat().st_mode) == 0o600
            assert saved["token"] != secret
            assert service.clients() == ()

    def test_refuses_world_writable_or_symlink_directories(self, tmp_path: Path) -> None:
        shared = tmp_path / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        with pytest.raises(ServiceError, match="write"):
            connect("demo", shared, app=probe_app)

        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        with pytest.raises(ServiceError, match="symlink"):
            connect("demo", link, app=probe_app)

        (tmp_path / "other").mkdir()
        (tmp_path / "demo").symlink_to(tmp_path / "other", target_is_directory=True)
        with pytest.raises(ServiceError, match="symlink"):
            connect("demo", tmp_path, app=probe_app)
        with pytest.raises(ValueError, match="app_id"):
            connect("../demo", tmp_path, app=probe_app)

    def test_redeem_rejects_a_non_loopback_url(self) -> None:
        ticket = secrets.token_urlsafe(32)
        with pytest.raises(ValueError, match="loopback"):
            redeem_ticket("http://example.com/", ticket)
        with pytest.raises(ValueError, match="loopback"):
            redeem_ticket("http://127.0.0.1:9/extra", ticket)
        with pytest.raises(ValueError, match="loopback"):
            redeem_ticket("http://user@127.0.0.1:9/", ticket)

    @pytest.mark.asyncio
    async def test_startup_refuses_a_non_loopback_bind(self) -> None:
        published: list[int] = []
        gate = _ServiceGate(
            probe_app,
            token=secrets.token_urlsafe(32),
            policy=ServicePolicy(),
            publish=published.append,
        )
        gate.bind(address=lambda: ("0.0.0.0", 80), shutdown=lambda: None)

        async def receive():
            return {"type": "http.disconnect"}

        async def send(_message) -> None:
            return None

        with pytest.raises(RuntimeError, match=r"127\.0\.0\.1"):
            await gate({"type": "pounce.worker.startup"}, receive, send)
        assert published == []

        gate.authority = "127.0.0.1:9"
        gate._authority = b"127.0.0.1:9"
        gate._origin = b"http://127.0.0.1:9"
        sent: list[dict[str, object]] = []

        async def capture(message) -> None:
            sent.append(message)

        await gate(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "query_string": b"",
                "headers": [(b"host", b"127.0.0.1:9"), (b"host", b"evil.test")],
            },
            receive,
            capture,
        )
        assert sent[0]["status"] == 403


@contextmanager
def socket_request(port: int) -> Iterator[bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
        sock.sendall(
            (
                f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Host: evil.test\r\nConnection: close\r\n\r\n"
            ).encode()
        )
        yield sock.recv(200)
