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


async def test_translations_follow_app_during_handlers_nested_renders_and_streams(
    tmp_path, monkeypatch
):
    import json
    import threading

    from chirp import EventStream, Stream, Suspense, Template
    from chirp.i18n import get_catalog, init_catalog, t

    monkeypatch.setattr("chirp.i18n._catalog", None)
    standalone = init_catalog(str(tmp_path))
    render_barrier = threading.Barrier(2, timeout=5)

    deferred_barrier = asyncio.Barrier(2)

    def make_app(label):
        directory = tmp_path / label
        directory.mkdir()
        for locale in ("en", "es"):
            (directory / f"{locale}.json").write_text(json.dumps({"message": f"{label}-{locale}"}))
        app = App(
            AppConfig(
                template_dir=str(directory),
                i18n_enabled=True,
                i18n_directory=str(directory),
                i18n_supported_locales=("en", "es"),
            )
        )

        @app.template_global("handler_translation")
        def handler_translation():
            return t("message")

        @app.template_global("wait_for_peer")
        def wait_for_peer():
            render_barrier.wait()
            return ""

        source = "{{ handler_translation() }}|{{ t('message') }}|{% trans %}message{% endtrans %}"
        (directory / "page.html").write_text(source)
        (directory / "stream.html").write_text("{{ wait_for_peer() }}" + source)

        @app.route("/")
        def index():
            assert get_catalog() is not standalone
            return Template("page.html")

        @app.route("/stream")
        def stream():
            return Stream("stream.html")

        (directory / "defer.html").write_text(
            "<main>{{ t('message') }}</main>"
            "{% block loaded %}{% if loaded is deferred %}pending{% else %}"
            "<p>{{ loaded }}|{% trans %}message{% endtrans %}</p>{% end %}{% end %}"
        )

        async def deferred_translation():
            await asyncio.wait_for(deferred_barrier.wait(), timeout=5)
            return t("message")

        @app.route("/suspense")
        def suspense():
            return Suspense("defer.html", loaded=deferred_translation())

        @app.route("/events")
        async def events():
            async def generate():
                yield await deferred_translation()

            return EventStream(generate())

        return app

    a, b = make_app("first"), make_app("second")

    @b.route("/nested")
    async def nested():
        return f"{t('message')} / {a.render(Template('page.html'))} / {t('message')}"

    a.freeze()
    b.freeze()
    assert get_catalog() is standalone
    assert a.render(Template("page.html")) == "first-en|first-en|first-en"

    async with TestClient(a) as first, TestClient(b) as second:
        spanish = {"Accept-Language": "es"}
        assert (await second.get("/nested", headers=spanish)).text == (
            "second-es / first-es|first-es|first-es / second-es"
        )
        expected = ["first-es|first-es|first-es", "second-en|second-en|second-en"]
        for path in ("/", "/stream"):
            results = await asyncio.gather(first.get(path, headers=spanish), second.get(path))
            assert [r.text for r in results] == expected

        pages = await asyncio.gather(
            first.get("/suspense", headers=spanish), second.get("/suspense")
        )
        for page, translated in zip(pages, ("first-es", "second-en"), strict=True):
            assert page.status == 200
            assert f"<main>{translated}</main>" in page.text
            assert f"<p>{translated}|{translated}</p>" in page.text

        streams = await asyncio.gather(
            first.sse("/events", headers=spanish, max_events=1),
            second.sse("/events", max_events=1),
        )
        assert [[event.data for event in stream.events] for stream in streams] == [
            ["first-es"],
            ["second-en"],
        ]

    assert get_catalog() is standalone
    assert t("message") == "message"


async def test_sync_handler_stream_context_is_owned_by_the_dispatch_task():
    from contextvars import ContextVar

    from chirp._internal.invoke import invoke, take_handler_runtime_context

    label = ContextVar("stream_label")
    barrier = asyncio.Barrier(2)

    async def capture(name, *, inline):
        await invoke(label.set, name, inline_sync=inline)
        await asyncio.wait_for(barrier.wait(), timeout=5)
        ctx = take_handler_runtime_context()
        assert ctx is not None
        return ctx.get(label)

    assert await asyncio.gather(
        capture("inline", inline=True), capture("worker", inline=False)
    ) == [
        "inline",
        "worker",
    ]


def test_fused_handler_calls_use_the_owning_catalog(tmp_path, monkeypatch):
    import json

    from pounce.sync_protocol import RawRequest

    from chirp.i18n import t

    (tmp_path / "en.json").write_text(json.dumps({"message": "owned"}))
    app = App(AppConfig(i18n_enabled=True, i18n_directory=str(tmp_path), template_dir=None))
    calls = []

    @app.route("/")
    def home() -> str:
        calls.append("handler")
        return t("message")

    raw = RawRequest(b"GET", b"/", b"", (), b"", ("localhost", 80), ("localhost", 80), b"1.1")
    # The compiled middleware requires ASGI. An empty chain below isolates
    # the eligible handler path without changing the production App configuration.
    assert app.handle_sync(raw) is None
    assert calls == []
    monkeypatch.setattr(app, "_middleware", ())
    response = app.handle_sync(raw)
    assert response.body == b"owned"
    assert calls == ["handler"]
