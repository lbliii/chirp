"""Measure a Chromium POST through Pounce, Burrow, Kida and htmx SSE to DOM mutation.

PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_rows --output /tmp/rows.json
Requires the dev and browser groups and Playwright Chromium. No CDN access.
One loopback client, one async worker, a file-backed SQLite window, no compression.
Each trial starts from identical rows. Excludes startup, initial snapshot, two
warm-up edits and one two-row correctness probe. No paint or WAN latency.
"""

import argparse
import json
import math
import sqlite3
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any

from kida import DictLoader
from playwright.sync_api import Browser, sync_playwright
from pounce.testing import TestServer

from benchmarks.core import environment_metadata, write_report
from benchmarks.pelt import _source_revision
from chirp.app import App
from chirp.config import AppConfig
from chirp.data import Database, shape
from chirp.data._burrow import Burrow, RowBlock, Window
from chirp.pages.reactive import BlockRef, DependencyIndex
from chirp.templating.returns import Template
from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

PAGE = """<!doctype html><html><head><title>Notes</title></head><body>
<div hx-sse:connect="/live" hx-config="sse: {pauseOnBackground: false}"></div>
{% def cell(note) %}<b>{{ note.body }}</b>{% end %}
<div id="feed">{% block feed %}<ol>{% for note in notes %}<li id="note-{{ note.id }}">{{ cell(note) }}</li>{% end %}</ol>{% end %}</div>
{% if note is defined %}{% block line %}{{ cell(note) }}{% end %}{% end %}
</body></html>"""

# Compare every row outside the timer. Await the POST as well so there is
# exactly one edit in flight. The observer can fire before fetch resolves.
DRIVER = """async ({size, steps, rows}) => {
    const feed = document.querySelector("#feed");
    const expected = Array.from({length:size}, (_,i) => "Note " + (size-i));
    const cells = () => Array.from(feed.querySelectorAll("li > b"));
    function verify(nodes) {
        if (nodes.length !== size || nodes.some((b,i) =>
            b.parentNode.id !== "note-" + (size-i) || b.textContent !== expected[i]))
            throw Error("DOM differs from complete ordered feed");
    }
    let before = cells();
    verify(before);
    const samples = [];
    for (let step = 0; step < steps + 3; ++step) {
        const key = 1 + ((step*37) % size);
        const keys = step === 0 ? [1,2] : [key];
        const body = "Edit " + step + " <&>";
        for (const k of keys) expected[size-k] = body;
        let start;
        const changed = new Promise((resolve,reject) => {
            const timer = setTimeout(() => reject(Error("Missing swap at " + step)), 4000);
            const observer = new MutationObserver(() => {
                if (!keys.every(k => document.getElementById("note-"+k)?.textContent === body))
                    return;
                const elapsed = performance.now() - start;
                clearTimeout(timer);
                observer.disconnect();
                resolve(elapsed);
            });
            observer.observe(feed, {childList:true, subtree:true, characterData:true});
        });
        start = performance.now();
        const [elapsed, response] = await Promise.all([
            changed, fetch("/edit/" + step, {method:"POST"})
        ]);
        if (!response.ok) throw Error("POST failed " + response.status);
        await response.text();
        const after = cells();
        verify(after);
        const replaced = after.filter((b,i) => before[i] !== b).length;
        if (replaced !== (rows ? keys.length : size))
            throw Error("Unexpected DOM replacements: " + replaced);
        before = after;
        if (step >= 3) samples.push({dom_ms:elapsed, replaced});
    }
    return samples;
}"""


def application(path: Path, window: Window, model: type, rows: bool, frames: list):
    app = App(AppConfig(htmx=True, extra_loaders=(DictLoader({"feed.html": PAGE}),)))
    index = DependencyIndex()
    index.register("notes", BlockRef("feed.html", "feed"))
    db = Database(f"sqlite:///{path}")
    watch: Burrow | None = None
    started = 0

    @app.on_shutdown
    async def close():
        await db.disconnect()

    @app.route("/")
    async def home():
        nonlocal watch
        await db.execute_script("""
            CREATE TABLE notes(id INTEGER PRIMARY KEY, tenant INTEGER NOT NULL,
                room INTEGER NOT NULL, body TEXT NOT NULL);
            CREATE INDEX feed ON notes(tenant,room,id DESC);
        """)
        await db.execute(
            """WITH RECURSIVE ids(i) AS
            (VALUES(1) UNION ALL SELECT i+1 FROM ids WHERE i < ?)
            INSERT INTO notes SELECT i,1,1,'Note ' || i FROM ids""",
            window.limit,
        )
        await db.execute_script(window.migration())
        watch = await Burrow.open(db, window, model, tenant=1, partition=1)
        return Template("feed.html", notes=())

    async def public_fixture(tenant: int, room: int) -> bool:
        return (tenant, room) == (1, 1)

    @app.route("/live", referenced=True)
    async def live():
        assert watch is not None
        return watch.stream(
            index,
            "notes",
            authorize=public_fixture,
            interval=5,
            row=RowBlock("line", "note", "note-") if rows else None,
        )

    @app.route("/edit/{step}", methods=["POST"])
    async def edit(step: int):
        key = 1 + (step * 37) % window.limit
        await db.execute(
            "UPDATE notes SET body=? WHERE id BETWEEN ? AND ?",
            f"Edit {step} <&>",
            key,
            2 if step == 0 else key,
        )
        assert watch is not None
        watch.notify()
        return "ok"

    async def capture(scope, receive, send):
        nonlocal started
        if scope.get("method") == "POST":
            started = perf_counter_ns()
        if scope.get("path") != "/live":
            return await app(scope, receive, send)

        async def measure(message):
            body = message.get("body", b"")
            if body.startswith(b"data: "):
                frames.append(
                    {
                        "server_ms": (perf_counter_ns() - started) / 1e6 if started else 0,
                        "sse_bytes": len(body),
                        "cells": body.count(b"<b>"),
                    }
                )
            await send(message)

        return await app(scope, receive, measure)

    return capture


def trial(browser: Browser, window: Window, model: type, rows: bool, steps: int):
    frames: list[dict[str, Any]] = []
    with TemporaryDirectory() as tmp:
        app = application(Path(tmp) / "bench.db", window, model, rows, frames)
        with TestServer(app, compression=False, worker_mode="async") as server:
            page = browser.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                _, unexpected = route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
                response = page.goto(server.url)
                assert response is not None
                assert response.ok, response
                page.wait_for_selector("#note-1 > b", timeout=5000)
                # No Playwright request routing on the timed local POSTs.
                page.unroute_all(behavior="wait")
                samples = page.evaluate(
                    DRIVER, {"size": window.limit, "steps": steps, "rows": rows}
                )
                assert not errors, errors
                assert not unexpected, unexpected
            except Exception as exc:
                exc.add_note(f"Browser errors: {errors}, frames: {frames[-3:]}")
                raise
            finally:
                page.close()
    assert len(frames) == steps + 4, len(frames)
    assert frames[0]["cells"] == window.limit
    assert frames[1]["cells"] == (2 if rows else window.limit)
    assert all(f["cells"] == (1 if rows else window.limit) for f in frames[2:])
    return [frame | sample for frame, sample in zip(frames[4:], samples, strict=True)]


def summarize(samples):
    times = sorted(s["dom_ms"] for s in samples)
    return {
        "dom_p50_ms": median(times),
        "dom_p95_ms": times[math.ceil(0.95 * len(times)) - 1],
        "server_p50_ms": median(s["server_ms"] for s in samples),
        "mean_bytes": sum(s["sse_bytes"] for s in samples) / len(samples),
        "cells": sum(s["cells"] for s in samples),
        "replaced": sum(s["replaced"] for s in samples),
    }


def compare(browser: Browser, size: int, steps: int, repeats: int, report: dict):
    window = Window("notes", "tenant", "room", ("id", "body"), size)

    @shape(window.sql, scope=window.tenant, name=f"BenchNote{size}")
    @dataclass(frozen=True, slots=True)
    class Note:
        id: int
        body: str

    runs = []
    report["runs"][str(size)] = runs
    for i in range(repeats):
        for rows in (False, True) if i % 2 == 0 else (True, False):
            mode = "rows" if rows else "full"
            samples = trial(browser, window, Note, rows, steps)
            runs.append({"mode": mode, "repeat": i, "samples": samples})
    result = {
        mode: summarize([s for r in runs if r["mode"] == mode for s in r["samples"]])
        for mode in ("full", "rows")
    }
    report["summary"][str(size)] = result
    print(size, json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".benchmarks/burrow-rows.json"))
    parser.add_argument("--sizes", type=int, nargs="+", default=[50, 500])
    parser.add_argument("--steps", type=int, default=25)
    parser.add_argument("--repeats", type=int, default=4)
    args = parser.parse_args()
    if min(args.sizes) < 2 or min(args.repeats, args.steps) < 1:
        parser.error("Need at least two rows and positive repeats and steps")
    if (
        sys.version_info[:2] != (3, 14)
        or not sysconfig.get_config_var("Py_GIL_DISABLED")
        or sys._is_gil_enabled()
    ):
        parser.error("Run with PYTHON_GIL=0 on CPython 3.14t")
    report: dict[str, Any] = {
        "schema": 1,
        "source": _source_revision(),
        "environment": environment_metadata(),
        "steps": args.steps,
        "repeats": args.repeats,
        "htmx": HTMX_GA,
        "sqlite": sqlite3.sqlite_version,
        "sizes": args.sizes,
        "runs": {},
        "summary": {},
        "complete": False,
    }
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            report["chromium"] = browser.version
            try:
                for size in args.sizes:
                    compare(browser, size, args.steps, args.repeats, report)
            finally:
                browser.close()
        assert not sys._is_gil_enabled(), "GIL enabled during run"
        report["complete"] = True
    except Exception as exc:
        report["failure"] = repr(exc)
        raise
    finally:
        write_report(report, args.output)


if __name__ == "__main__":
    main()
