"""Tests for chirp.server.sync_handler — fused sync path."""

from pounce.sync_protocol import RawRequest, RawResponse

from chirp._internal.invoke_plan import compile_invoke_plan
from chirp.routing.route import Route
from chirp.routing.router import Router
from chirp.server.sync_handler import handle_sync


def _json_handler() -> dict:
    return {"message": "hello", "count": 42}


def _html_handler() -> str:
    return "<html>ok</html>"


def _bytes_handler() -> bytes:
    return b"binary"


def _with_request(request) -> dict:
    return {"path": request.path}


def _route(path: str, handler, plan=None) -> Route:
    if plan is None:
        plan = compile_invoke_plan(handler)
    return Route(path=path, handler=handler, methods=frozenset({"GET"}), invoke_plan=plan)


def _raw(method: bytes = b"GET", path: bytes = b"/", query: bytes = b"") -> RawRequest:
    return RawRequest(
        method=method,
        path=path + (b"?" + query if query else b""),
        query_string=query,
        headers=(),
        body=b"",
        client=("127.0.0.1", 12345),
        server=("127.0.0.1", 8000),
        http_version=b"1.1",
    )


def test_handle_sync_returns_none_with_middleware() -> None:
    router = Router()
    router.add(_route("/", _json_handler))
    router.compile()
    raw = _raw(path=b"/")
    result = handle_sync(raw, router, middleware=(lambda r, n: n(r),), providers=None)
    assert result is None


def test_handle_sync_json_response() -> None:
    router = Router()
    router.add(_route("/", _json_handler))
    router.compile()
    raw = _raw(path=b"/")
    result = handle_sync(raw, router, middleware=(), providers=None)
    assert isinstance(result, RawResponse)
    assert result.status == 200
    assert b"application/json" in result.headers[0][1]
    assert result.body == b'{"message":"hello","count":42}'


def test_handle_sync_str_response() -> None:
    router = Router()
    router.add(_route("/html", _html_handler))
    router.compile()
    raw = _raw(path=b"/html")
    result = handle_sync(raw, router, middleware=(), providers=None)
    assert isinstance(result, RawResponse)
    assert result.status == 200
    assert b"text/html" in result.headers[0][1]
    assert result.body == b"<html>ok</html>"


def test_handle_sync_bytes_response() -> None:
    router = Router()
    router.add(_route("/bin", _bytes_handler))
    router.compile()
    raw = _raw(path=b"/bin")
    result = handle_sync(raw, router, middleware=(), providers=None)
    assert isinstance(result, RawResponse)
    assert result.status == 200
    assert result.body == b"binary"


def test_handle_sync_not_found_returns_none() -> None:
    router = Router()
    router.add(_route("/known", _json_handler))
    router.compile()
    raw = _raw(path=b"/unknown")
    result = handle_sync(raw, router, middleware=(), providers=None)
    assert result is None


def test_handle_sync_with_request_param() -> None:
    router = Router()
    router.add(_route("/with-req", _with_request))
    router.compile()
    raw = _raw(path=b"/with-req")
    result = handle_sync(raw, router, middleware=(), providers=None)
    assert isinstance(result, RawResponse)
    assert result.body == b'{"path":"/with-req"}'


def test_handle_sync_non_ascii_path_returns_none() -> None:
    router = Router()
    router.add(_route("/", _json_handler))
    router.compile()
    raw = _raw(path=b"/caf\xc3\xa9")
    result = handle_sync(raw, router, middleware=(), providers=None)
    assert result is None


def _middleware_free_app():
    from chirp import App, AppConfig

    app = App(AppConfig(template_dir=None))
    return app


def _freeze_without_middleware(app) -> None:
    app.freeze()
    # Builtin middleware forces App.handle_sync() to fall through. Clearing it
    # isolates the fused path the same way Pounce SyncWorker uses it.
    app._middleware = ()
    if app._router is not None:
        app._runtime_state.middleware = ()


async def _dispatch_like_pounce(app, raw: RawRequest, method: str, path: str):
    """Mirror Pounce SyncWorker: fused path first, ASGI only when it returns None."""
    from chirp.testing import TestClient

    fused = app.handle_sync(raw)
    if fused is not None:
        headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in fused.headers}
        return fused.status, headers, fused.body
    async with TestClient(app) as client:
        response = await client.request(method, path)
    header_map = {name.lower(): value for name, value in response.headers}
    header_map["content-type"] = response.content_type
    cookies = [value for name, value in response.headers if name.lower() == "set-cookie"]
    if cookies:
        header_map["set-cookie"] = cookies[0] if len(cookies) == 1 else cookies
    body = response.body if isinstance(response.body, bytes) else response.body.encode()
    return response.status, header_map, body


async def test_pounce_post_handler_runs_once() -> None:
    app = _middleware_free_app()
    calls: list[str] = []

    @app.route("/count", methods=["POST"])
    def count() -> str:
        calls.append("count")
        return "ok"

    _freeze_without_middleware(app)
    raw = _raw(method=b"POST", path=b"/count")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "POST", "/count")
    assert status == 200
    assert body == b"ok"
    assert calls == ["count"]


async def test_pounce_response_return_runs_once_and_keeps_headers() -> None:
    from chirp import Response

    app = _middleware_free_app()
    calls: list[str] = []

    @app.route("/cookie", methods=["POST"])
    def cookie() -> Response:
        calls.append("cookie")
        return (
            Response("saved", status=201, content_type="text/plain; charset=utf-8")
            .with_header("X-Test", "yes")
            .with_cookie("sid", "abc", httponly=True)
        )

    _freeze_without_middleware(app)
    raw = _raw(method=b"POST", path=b"/cookie")
    status, headers, body = await _dispatch_like_pounce(app, raw, "POST", "/cookie")
    assert calls == ["cookie"]
    assert status == 201
    assert body == b"saved"
    assert headers.get("x-test") == "yes" or headers.get("X-Test") == "yes"
    set_cookie = headers.get("set-cookie", "")
    if isinstance(set_cookie, list):
        set_cookie = ";".join(set_cookie)
    assert "sid=abc" in set_cookie


async def test_pounce_http_error_runs_once() -> None:
    from chirp.errors import HTTPError

    app = _middleware_free_app()
    calls: list[str] = []

    @app.route("/missing", methods=["POST"])
    def missing() -> str:
        calls.append("missing")
        raise HTTPError(404, "gone")

    _freeze_without_middleware(app)
    raw = _raw(method=b"POST", path=b"/missing")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "POST", "/missing")
    assert calls == ["missing"]
    assert status == 404
    assert b"gone" in body


async def test_pounce_unexpected_exception_runs_once() -> None:
    app = _middleware_free_app()
    calls: list[str] = []

    @app.route("/boom", methods=["POST"])
    def boom() -> str:
        calls.append("boom")
        raise RuntimeError("boom")

    _freeze_without_middleware(app)
    raw = _raw(method=b"POST", path=b"/boom")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "POST", "/boom")
    assert calls == ["boom"]
    assert status == 500
    assert b"Internal Server Error" in body


async def test_pounce_unannotated_template_runs_once(tmp_path) -> None:
    from chirp import App, AppConfig
    from chirp.templating.returns import Template

    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    (template_dir / "page.html").write_text("hello {{ name }}")
    app = App(AppConfig(template_dir=str(template_dir)))
    calls: list[str] = []

    @app.route("/page")
    def page():
        calls.append("page")
        return Template("page.html", name="world")

    _freeze_without_middleware(app)
    raw = _raw(path=b"/page")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "GET", "/page")
    assert calls == ["page"]
    assert status == 200
    assert b"hello world" in body


async def test_pounce_non_ascii_path_does_not_crash() -> None:
    app = _middleware_free_app()

    @app.route("/café")
    def cafe() -> str:
        return "cafe"

    _freeze_without_middleware(app)
    raw = _raw(path=b"/caf\xc3\xa9")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "GET", "/café")
    assert status == 200
    assert body == b"cafe"


async def test_fused_path_skips_before_invoke_when_error_handlers_registered() -> None:
    from chirp.errors import HTTPError

    app = _middleware_free_app()
    calls: list[str] = []

    @app.error(404)
    def not_found() -> str:
        return "custom 404"

    @app.route("/missing")
    def missing() -> str:
        calls.append("missing")
        raise HTTPError(404, "gone")

    _freeze_without_middleware(app)
    raw = _raw(path=b"/missing")
    assert app.handle_sync(raw) is None
    assert calls == []


async def test_pounce_custom_404_handler_runs_once() -> None:
    from chirp.errors import HTTPError

    app = _middleware_free_app()
    route_calls: list[str] = []
    error_calls: list[str] = []

    @app.error(404)
    def not_found() -> str:
        error_calls.append("404")
        return "custom 404"

    @app.route("/missing")
    def missing() -> str:
        route_calls.append("missing")
        raise HTTPError(404, "gone")

    _freeze_without_middleware(app)
    raw = _raw(path=b"/missing")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "GET", "/missing")
    assert route_calls == ["missing"]
    assert error_calls == ["404"]
    assert status == 404
    assert body == b"custom 404"


async def test_pounce_custom_500_handler_runs_once() -> None:
    app = _middleware_free_app()
    route_calls: list[str] = []
    error_calls: list[str] = []

    @app.error(500)
    def server_error():
        from chirp import Response

        error_calls.append("500")
        return Response("custom 500", status=500)

    @app.route("/boom")
    def boom() -> str:
        route_calls.append("boom")
        raise RuntimeError("boom")

    _freeze_without_middleware(app)
    raw = _raw(path=b"/boom")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "GET", "/boom")
    assert route_calls == ["boom"]
    assert error_calls == ["500"]
    assert status == 500
    assert body == b"custom 500"


async def test_pounce_custom_http_error_subclass_handler_runs_once() -> None:
    from chirp.errors import HTTPError

    class TeapotError(HTTPError):
        def __init__(self) -> None:
            super().__init__(status=418, detail="short and stout")

    app = _middleware_free_app()
    route_calls: list[str] = []
    error_calls: list[str] = []

    @app.error(TeapotError)
    def teapot() -> str:
        error_calls.append("teapot")
        return "custom teapot"

    @app.route("/tea")
    def tea() -> str:
        route_calls.append("tea")
        raise TeapotError()

    _freeze_without_middleware(app)
    raw = _raw(path=b"/tea")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "GET", "/tea")
    assert route_calls == ["tea"]
    assert error_calls == ["teapot"]
    assert status == 418
    assert body == b"custom teapot"


async def test_success_route_runs_once_when_error_handlers_registered() -> None:
    app = _middleware_free_app()
    calls: list[str] = []

    @app.error(404)
    def not_found() -> str:
        return "custom 404"

    @app.route("/ok")
    def ok() -> str:
        calls.append("ok")
        return "ok"

    _freeze_without_middleware(app)
    raw = _raw(path=b"/ok")
    status, _headers, body = await _dispatch_like_pounce(app, raw, "GET", "/ok")
    assert status == 200
    assert body == b"ok"
    assert calls == ["ok"]


async def test_fused_success_path_still_used_without_error_handlers() -> None:
    app = _middleware_free_app()
    calls: list[str] = []

    @app.route("/ok")
    def ok() -> str:
        calls.append("ok")
        return "ok"

    _freeze_without_middleware(app)
    raw = _raw(path=b"/ok")
    fused = app.handle_sync(raw)
    assert fused is not None
    assert fused.body == b"ok"
    assert calls == ["ok"]


def test_handle_sync_never_returns_none_after_invoking_handler() -> None:
    from chirp.errors import HTTPError
    from chirp.http.response import Response

    invoked = {"count": 0}

    def boom() -> str:
        invoked["count"] += 1
        raise RuntimeError("boom")

    def http_error() -> str:
        invoked["count"] += 1
        raise HTTPError(418, "teapot")

    def response_handler() -> Response:
        invoked["count"] += 1
        return Response("ok")

    router = Router()
    router.add(_route("/boom", boom))
    router.add(_route("/teapot", http_error))
    router.add(_route("/response", response_handler))
    router.compile()

    for path in (b"/boom", b"/teapot", b"/response"):
        invoked["count"] = 0
        result = handle_sync(_raw(path=path), router, middleware=(), providers=None)
        if invoked["count"]:
            assert result is not None
