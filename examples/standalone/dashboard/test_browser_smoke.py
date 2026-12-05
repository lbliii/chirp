"""Exercise the weather dashboard's targeted SSE updates in Chromium."""

import asyncio
import sys
from concurrent.futures import Future
from threading import Event
from types import SimpleNamespace

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_sensor_ticks_replace_only_their_card_and_the_summary(example_app, browser, monkeypatch):
    module = sys.modules["example_dashboard"]

    def reading(sensor, temperature=10.0, wind=5.0):
        return module.SensorReading(
            sensor, module.SENSORS[sensor], temperature, 50.0, wind, "12:34:56"
        )

    monkeypatch.setattr(module, "_make_reading", reading)
    module._seed_readings()
    replacements = {"rooftop": (30.0, 35.0), "garden": (40.0, 55.0)}
    monkeypatch.setattr(
        module, "_make_reading", lambda sensor: reading(sensor, *replacements[sensor])
    )
    sensors = iter(replacements)
    monkeypatch.setattr(
        module, "random", SimpleNamespace(choice=lambda _: next(sensors), uniform=lambda *_: 1)
    )
    second_tick = Future()
    stop = Future()
    gates = iter((second_tick, stop))
    disconnected = Event()

    async def delay(_):
        gate = next(gates)
        try:
            await asyncio.wrap_future(gate)
        finally:
            if gate is stop:
                disconnected.set()

    monkeypatch.setattr(module, "asyncio", SimpleNamespace(sleep=delay))
    with (
        TestServer(example_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        stream_requests = []
        page.on(
            "request",
            lambda request: (
                stream_requests.append(request) if request.url == f"{server.url}/events" else None
            ),
        )
        page.goto(server.url)
        expect(page.locator("#sensor-rooftop .temp")).to_have_text("30.0°C")
        expect(page.locator("#sensor-garden .temp")).to_have_text("10.0°C")
        expect(page.locator("#summary")).to_contain_text("Avg temp: 13.3°C")
        expect(page.locator("#summary")).to_contain_text("Max wind: 35.0 kph")
        untouched = page.locator("#sensor-lakeside")
        untouched.evaluate("node => window.untouchedSensor = node")

        second_tick.set_result(None)
        expect(page.locator("#sensor-garden .temp")).to_have_text("40.0°C")
        expect(page.locator("#sensor-rooftop .temp")).to_have_text("30.0°C")
        expect(page.locator("#summary")).to_contain_text("Avg temp: 18.3°C")
        expect(page.locator("#summary")).to_contain_text("Max wind: 55.0 kph")
        assert untouched.evaluate("node => node === window.untouchedSensor")
        assert page.locator(".grid > .card").evaluate_all(
            "cards => cards.map(card => card.id).sort()"
        ) == sorted(f"sensor-{sensor}" for sensor in module.SENSORS)
        expect(page.locator(".card")).to_have_count(6)
        expect(page.locator("#summary")).to_have_count(1)
        assert len(stream_requests) == 1
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert sorted(loaded) == sorted(assets)
        assert not unexpected

        page.close()
        assert disconnected.wait(timeout=3)
