"""Core request, streaming and worker context boundaries."""

import contextvars
import json
from pathlib import Path

from chirp import (
    App,
    AppConfig,
    EventStream,
    Request,
    Response,
    SSEEvent,
)
from chirp.testing import TestClient

# ---------------------------------------------------------------------------
# Shared ContextVar (simulates the httpx client pattern in all AI examples)
# ---------------------------------------------------------------------------

_api_client_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "boundary_test_client", default=None
)

TEMPLATES_DIR = Path(__file__).parent / "templates" / "boundary"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_chirp_only_app() -> App:
    """Minimal Chirp app."""
    config = AppConfig(template_dir=TEMPLATES_DIR)
    app = App(config=config)

    @app.on_worker_startup
    async def startup():
        _api_client_var.set("chirp-only-client")

    @app.on_worker_shutdown
    async def shutdown():
        _api_client_var.set(None)

    @app.route("/")
    def index():
        value = _api_client_var.get()
        return Response(body=json.dumps({"client": value}), content_type="application/json")

    @app.route("/api/check")
    def api_check():
        value = _api_client_var.get()
        body = json.dumps({"contextvar": value, "source": "chirp-only"})
        return Response(body=body, content_type="application/json")

    @app.route("/chat", methods=["POST"])
    async def post_chat(request: Request):
        form = await request.form()
        message = form.get("message", "")
        value = _api_client_var.get()
        body = json.dumps(
            {
                "message": message,
                "contextvar": value,
                "source": "chirp-only",
            }
        )
        return Response(body=body, content_type="application/json")

    @app.route("/stream")
    def stream():
        async def generate():
            value = _api_client_var.get()
            for i in range(3):
                yield SSEEvent(
                    event="token",
                    data=json.dumps({"idx": i, "client": value}),
                )
            yield SSEEvent(event="done", data="complete")

        return EventStream(generate())

    return app


class TestChirpOnly:
    """Framework-only tests — if these fail, it's Chirp's fault."""

    async def test_contextvar_set_in_worker_startup(self):
        """Worker startup hook runs and sets ContextVar."""
        app = _make_chirp_only_app()
        async with TestClient(app) as client:
            resp = await client.get("/api/check")
            data = json.loads(resp.text)
            assert data["contextvar"] == "chirp-only-client"

    async def test_contextvar_visible_in_post_handler(self):
        """POST handler reads ContextVar set in worker startup."""
        app = _make_chirp_only_app()
        async with TestClient(app) as client:
            resp = await client.post(
                "/chat",
                data={"message": "hello"},
            )
            data = json.loads(resp.text)
            assert data["contextvar"] == "chirp-only-client", (
                f"Chirp POST handler lost ContextVar: {data}"
            )
            assert data["message"] == "hello"

    async def test_contextvar_visible_in_sse_generator(self):
        """SSE generator reads ContextVar set in worker startup."""
        app = _make_chirp_only_app()
        async with TestClient(app) as client:
            result = await client.sse("/stream", max_events=5)
            assert result.status == 200
            token_events = [e for e in result.events if e.event == "token"]
            assert len(token_events) >= 1
            data = json.loads(token_events[0].data)
            assert data["client"] == "chirp-only-client", (
                f"Chirp SSE generator lost ContextVar: {data}"
            )

    async def test_contextvar_stable_across_requests(self):
        """Multiple sequential requests all see the same ContextVar."""
        app = _make_chirp_only_app()
        async with TestClient(app) as client:
            for i in range(5):
                resp = await client.get("/api/check")
                data = json.loads(resp.text)
                assert data["contextvar"] == "chirp-only-client", (
                    f"Request {i}: ContextVar was {data['contextvar']!r}"
                )
