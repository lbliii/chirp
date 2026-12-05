"""Independent Apps retain ownership of their handlers' runtime bindings."""

import asyncio

import pytest

from chirp import App, AppConfig, InlineTemplate, SignalEmit
from chirp.context import get_request
from chirp.middleware.session_signals import SessionSignalConfig, SessionSignalMiddleware
from chirp.testing import TestClient


@pytest.mark.parametrize("reverse_startup", [False, True])
async def test_signal_emit_updates_the_serving_app_and_session(tmp_path, reverse_startup):
    def make_app(label):
        app = App(AppConfig(template_dir=str(tmp_path)))
        app.signal("balance", audience="session")(lambda: None)
        app.add_middleware(
            SessionSignalMiddleware(
                SessionSignalConfig(
                    app=app,
                    audience_key=lambda: get_request().headers.get("visitor", ""),
                    seeds={},
                    require_authenticated=False,
                )
            )
        )

        @app.route("/", methods=["POST"])
        def update():
            return SignalEmit(("balance", label)), 202

        @app.route("/")
        def read():
            return InlineTemplate("{{ signal('balance') }}")

        return app

    a, b = make_app("first"), make_app("second")
    for app in (b, a) if reverse_startup else (a, b):
        app.freeze()

    visitor = {"visitor": "same-session"}
    async with TestClient(a) as first, TestClient(b) as second:
        assert (await first.post("/", headers=visitor)).status == 202
        assert ">first</span>" in (await first.get("/", headers=visitor)).text
        assert "></span>" in (await second.get("/", headers=visitor)).text
        responses = await asyncio.gather(
            first.post("/", headers=visitor), second.post("/", headers=visitor)
        )
        assert [response.status for response in responses] == [202, 202]
        assert ">first</span>" in (await first.get("/", headers=visitor)).text
        assert ">second</span>" in (await second.get("/", headers=visitor)).text
        assert "></span>" in (await first.get("/", headers={"visitor": "other"})).text


async def test_app_without_signals_rejects_its_own_emit(tmp_path):
    configured = App(AppConfig(template_dir=str(tmp_path)))
    configured.signal("n", initial=lambda: 0)(lambda: None)
    empty = App(AppConfig(template_dir=None))

    @empty.route("/", methods=["POST"])
    def missing():
        return SignalEmit(("n", 1))

    async with TestClient(configured), TestClient(empty) as client:
        assert (await client.post("/")).status == 500
        assert ">0</span>" in configured.render(InlineTemplate("{{ signal('n') }}"))
