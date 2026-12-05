"""Prove that the live dashboard updates real SQLite-backed orders in Chromium."""

import asyncio
import sqlite3
from concurrent.futures import Future
from contextlib import closing
from threading import Event
from types import SimpleNamespace

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_new_orders_and_metrics_arrive_together(
    example_app, dashboard_module, browser, monkeypatch
):
    first_tick, second_tick, stop = Future(), Future(), Future()
    gates = iter((first_tick, second_tick, stop))
    disconnected = Event()

    async def delay(_):
        gate = next(gates)
        try:
            await asyncio.wrap_future(gate)
        finally:
            if gate is stop:
                disconnected.set()

    monkeypatch.setattr(dashboard_module, "asyncio", SimpleNamespace(sleep=delay))
    monkeypatch.setattr(
        dashboard_module,
        "random",
        SimpleNamespace(choice=lambda items: items[0], uniform=lambda *_: 1),
    )
    with (
        TestServer(example_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        streams = []
        page.on(
            "request",
            lambda request: (
                streams.append(request) if request.url == f"{server.url}/events" else None
            ),
        )
        page.goto(server.url)
        metrics = page.locator("#stats_bar .value")
        rows = page.locator("#orders > tr")
        expect(metrics).to_have_text(["12", "$359.88", "12", "$29.99"])
        expect(rows).to_have_count(10)
        expect(rows.first.locator("td").first).to_have_text("12")
        header = page.get_by_role("heading", name="Live Sales Dashboard")
        header.evaluate("node => window.dashboardHeader = node")

        first_tick.set_result(None)
        expect(rows.first.locator("td").first).to_have_text("13")
        expect(metrics).to_have_text(["13", "$389.87", "13", "$29.99"])

        second_tick.set_result(None)
        expect(rows.first.locator("td").first).to_have_text("14")
        expect(rows.nth(1).locator("td").first).to_have_text("13")
        expect(rows).to_have_count(10)
        expect(metrics).to_have_text(["14", "$419.86", "14", "$29.99"])
        assert header.evaluate("node => node === window.dashboardHeader")
        expect(page.locator("#orders, #stats_bar, #orders_table")).to_have_count(3)
        ids = rows.evaluate_all("rows => rows.map(row => row.id)")
        assert len(ids) == len(set(ids))
        assert len(streams) == 1
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert sorted(loaded) == sorted(assets)
        assert not unexpected

        page.close()
        assert disconnected.wait(timeout=3)

    with closing(sqlite3.connect(dashboard_module.DB_PATH)) as db:
        assert db.execute("SELECT count(*), max(id) FROM orders").fetchone() == (14, 14)
        assert db.execute("SELECT status FROM orders WHERE id >= 13 ORDER BY id").fetchall() == [
            ("pending",),
            ("pending",),
        ]
