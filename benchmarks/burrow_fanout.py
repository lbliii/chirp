"""Measure one local POST through the last htmx subscriber's DOM change.

PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_fanout --output /tmp/fanout.json

Independent documents and SSE connections in Chromium. Group at most four
frames per isolated browser context to stay under the HTTP/1 connection limit.
The caller waits for every viewer before issuing the next write.
"""

import argparse
import asyncio
import json
import math
import sqlite3
import sys
import sysconfig
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any
from unittest.mock import patch

from kida import DictLoader
from kida import Template as KidaTemplate
from playwright.sync_api import Browser, sync_playwright
from pounce.testing import TestServer

from benchmarks.burrow_rows import PAGE
from benchmarks.core import environment_metadata, write_report
from benchmarks.pelt import _source_revision
from chirp.app import App
from chirp.config import AppConfig
from chirp.data import Database, shape
from chirp.data._burrow import Burrow, Delivery, RowBlock, SharedRows, Window
from chirp.pages.reactive import BlockRef, DependencyIndex
from chirp.realtime.events import SSEEvent
from chirp.templating.returns import Template
from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

WINDOW = Window("notes", "tenant", "room", ("id", "body", "tags"), 50)
ROW = RowBlock("line", "note", "note-")
SOURCE = PAGE.replace('connect="/live"', 'connect="/live/{{ viewer }}"')
RICH = SOURCE.replace(
    "<b>{{ note.body }}</b>",
    """<b>{{ note.body }}</b>
<a href="/notes/{{ note.id }}">Open note {{ note.id }}</a>
<ul aria-label="Tags">{% for tag in note.tags.split(',') %}
<li><a href="/tags/{{ tag }}" data-key="{{ note.id }}-{{ tag }}">{{ tag | upper }}</a></li>
{% end %}</ul><small>{{ note.body | length }} characters</small>""",
)
GROUP = 4
WARM = 3


@shape(WINDOW.sql, scope=WINDOW.tenant)
@dataclass(frozen=True, slots=True)
class FanoutNote:
    id: int
    body: str
    tags: str


@dataclass
class Update:
    started: int
    frames: dict[int, tuple[float, bytes]] = field(default_factory=dict)
    checks: Counter[int] = field(default_factory=Counter)
    renders: int = 0
    render_ns: int = 0
    encodes: int = 0
    callers: dict[int, asyncio.Task[Any] | None] = field(default_factory=dict)
    handoffs: int = 0


def application(
    path: Path, mode: str, viewers: int, updates: list[Update], source: str, *, transport=None
):
    app = App(
        AppConfig(
            htmx=True,
            extra_loaders=(
                DictLoader(
                    {
                        "feed.html": source,
                        "host.html": "<!doctype html><html><head></head><body></body></html>",
                    }
                ),
            ),
        )
    )
    db = Database(f"sqlite:///{path}")
    index = DependencyIndex()
    index.register("notes", BlockRef("feed.html", "feed"))
    watch: Burrow[FanoutNote] | None = None
    row: SharedRows[FanoutNote] | RowBlock = ROW

    @app.on_shutdown
    async def close():
        await db.disconnect()

    @app.route("/")
    async def home():
        nonlocal watch, row
        if watch is None:
            await db.execute_script("""
                CREATE TABLE notes (id INTEGER PRIMARY KEY, tenant INTEGER NOT NULL,
                    room INTEGER NOT NULL, body TEXT NOT NULL, tags TEXT NOT NULL);
                CREATE INDEX feed ON notes(tenant,room,id DESC);
            """)
            await db.execute(
                """WITH RECURSIVE ids(i) AS
                (VALUES(1) UNION ALL SELECT i+1 FROM ids WHERE i < ?)
                INSERT INTO notes SELECT i,1,1,'Note ' || i,
                'python,kida,sqlite,htmx,chirp,burrow,sse,web' FROM ids""",
                WINDOW.limit,
            )
            await db.execute_script(WINDOW.migration())
            watch = await Burrow.open(db, WINDOW, FanoutNote, tenant=1, partition=1)
            if mode != "private":
                delivery: Delivery = (
                    "direct" if mode == "direct" else "frame" if mode == "frame" else "html"
                )
                row = watch.share_rows(
                    ROW,
                    template_name="feed.html",
                    source=source,
                    delivery=delivery,
                    transport=transport,
                )
        return Template("host.html")

    @app.route("/view/{viewer}")
    async def view(viewer: int):
        return Template("feed.html", viewer=viewer, notes=())

    @app.route("/live/{viewer}", referenced=True)
    async def live(viewer: int):
        assert watch is not None

        async def authorized(tenant: int, room: int) -> bool:
            if updates:
                updates[-1].checks[viewer] += 1
                updates[-1].callers[viewer] = asyncio.current_task()
            return (tenant, room) == (1, 1) and 0 <= viewer < viewers

        return watch.stream(index, "notes", authorize=authorized, interval=60, row=row)

    @app.route("/edit/{step}", methods=["POST"])
    async def edit(step: int):
        assert watch is not None
        await db.execute(
            "UPDATE notes SET body=? WHERE id=?", f"Edit {step} <&>", 1 + (37 * step) % WINDOW.limit
        )
        watch.notify()
        return "ok"

    async def capture(scope, receive, send):
        if scope.get("method") == "POST":
            updates.append(Update(perf_counter_ns()))
        path = scope.get("path", "")
        if not path.startswith("/live/"):
            return await app(scope, receive, send)
        viewer = int(path.rsplit("/", 1)[1])

        async def measure(message):
            body = message.get("body", b"")
            if updates and body.startswith(b"data: "):
                update = updates[-1]
                elapsed = (perf_counter_ns() - update.started) / 1e6
                assert viewer not in update.frames, "Duplicate delivery"
                update.frames[viewer] = elapsed, body
                update.handoffs += int(update.callers.pop(viewer) is not asyncio.current_task())
            await send(message)

        return await app(scope, receive, measure)

    return capture


# Each controller and its same-origin child documents share a time origin
# within the controller. Translate to browser time across controllers.
INSTALL = """async ({first, count, size}) => {
    const timeout = (message) => new Promise((_, reject) =>
        setTimeout(() => reject(Error(message)), 15000));
    const ready = Array.from({length:count}, (_,i) => new Promise(resolve => {
        const frame=document.createElement("iframe");
        frame.src="/view/"+(first+i);
        frame.onload=() => {
            const doc=frame.contentDocument;
            const feed=doc.getElementById("feed");
            const cells=() => Array.from(feed.querySelectorAll("li > b"));
            const init=() => {
                if (!doc.getElementById("note-1")) return;
                observer.disconnect();
                const before=cells();
                if (before.length!==size || before.some((b,j)=>
                    b.parentNode.id!=="note-"+(size-j) || b.textContent!=="Note "+(size-j)))
                    throw Error("Invalid initial snapshot");
                const state={times:[],waiter:null};
                const changed=new MutationObserver(() => {
                    const step=state.times.length;
                    const key=1+(37*step)%size;
                    const cell=doc.querySelector("#note-"+key+" > b");
                    if (cell?.textContent!=="Edit "+step+" <&>") return;
                    state.times.push(performance.timeOrigin+performance.now());
                    if (before[size-key]===cell) throw Error("Expected changed cell");
                    before[size-key]=cell;
                    if (state.waiter) state.waiter();
                });
                changed.observe(feed,{subtree:true,childList:true,characterData:true});
                state.verify=() => {
                    const after=cells();
                    if (after.length!==size || after.some((b,j)=>b!==before[j]
                        || b.parentNode.id!=="note-"+(size-j)))
                        throw Error("Unexpected cell replacement or reordering");
                };
                resolve(state);
            };
            const observer=new MutationObserver(init);
            observer.observe(feed,{childList:true,subtree:true});
            init();
        };
        document.body.append(frame);
    }));
    window.viewers=await Promise.race([Promise.all(ready), timeout("Initial SSE timeout")]);
    window.waitAll=step => Promise.all(viewers.map(state => new Promise((resolve,reject)=>{
        const timer=setTimeout(()=>reject(Error("Missing edit "+step)), 5000);
        const done=()=>{clearTimeout(timer);state.waiter=null;resolve(state.times[step]);};
        if (state.times.length>step) done(); else state.waiter=done;
    })));
}"""
POST = """async step => {
    const start=performance.timeOrigin+performance.now();
    const response=await fetch("/edit/"+step,{method:"POST"});
    if (!response.ok) throw Error("POST "+response.status);
    await response.text();
    return start;
}"""


def drive(browser: Browser, url: str, viewers: int, steps: int):
    pages = []
    errors: list[str] = []
    assets = htmx_browser_assets(HTMX_GA)
    try:
        for first in range(0, viewers, GROUP):
            page = browser.new_page()
            pages.append(page)
            page.on("pageerror", lambda error: errors.append(str(error)))
            _, unexpected = route_browser_assets(page, url, assets)
            page.goto(url)
            page.evaluate(
                INSTALL,
                {"first": first, "count": min(GROUP, viewers - first), "size": WINDOW.limit},
            )
            assert not unexpected, unexpected
            page.unroute_all(behavior="wait")
        times = []
        for step in range(steps + WARM):
            start = pages[0].evaluate(POST, step)
            stamps = [
                stamp for page in pages for stamp in page.evaluate("step=>waitAll(step)", step)
            ]
            times.append([stamp - start for stamp in stamps])
        for page in pages:
            page.evaluate("()=>viewers.forEach(v=>v.verify())")
        assert not errors, errors
        return times
    except Exception as exc:
        exc.add_note(f"Chromium errors: {errors}")
        raise
    finally:
        for page in pages:
            page.close()


def trial(browser: Browser, viewers: int, mode: str, steps: int, rich: bool):
    updates: list[Update] = []
    render = KidaTemplate.render_block
    encode = SSEEvent.encode

    def counted_encode(event):
        if updates and event.data.startswith("<hx-partial "):
            updates[-1].encodes += 1
        return encode(event)

    def counted(template, block_name, *args, **kwargs):
        if block_name != "line":
            return render(template, block_name, *args, **kwargs)
        start = perf_counter_ns()
        html = render(template, block_name, *args, **kwargs)
        updates[-1].render_ns += perf_counter_ns() - start
        updates[-1].renders += 1
        return html

    with (
        TemporaryDirectory() as tmp,
        patch.object(KidaTemplate, "render_block", counted),
        patch.object(SSEEvent, "encode", counted_encode),
    ):
        app = application(Path(tmp) / "bench.db", mode, viewers, updates, RICH if rich else SOURCE)
        with TestServer(app, compression=False, worker_mode="async") as server:
            times = drive(browser, server.url, viewers, steps)

    samples = []
    for step, (update, elapsed) in enumerate(zip(updates, times, strict=True)):
        assert set(update.frames) == set(range(viewers))
        assert update.renders == (viewers if mode == "private" else 1), update.renders
        buffers = len({id(data) for _, data in update.frames.values()})
        assert buffers == (1 if mode in ("frame", "direct") else viewers), buffers
        assert update.encodes == buffers, update.encodes
        assert update.handoffs == (0 if mode == "direct" else viewers), update.handoffs
        assert all(update.checks[i] >= 2 for i in range(viewers))
        bodies = {data for _, data in update.frames.values()}
        assert len(bodies) == 1
        body = bodies.pop()
        assert body.count(b"<b>") == 1
        assert body.count(b"data-key=") == (8 if rich else 0)
        assert min(elapsed) > 0
        if step >= WARM:
            samples.append(
                {
                    "dom_ms": elapsed,
                    "last_ms": max(elapsed),
                    "server_ms": max(t for t, _ in update.frames.values()),
                    "checks": sum(update.checks.values()),
                    "renders": update.renders,
                    "encodes": update.encodes,
                    "buffers": buffers,
                    "handoffs": update.handoffs,
                    "spread_ms": max(t for t, _ in update.frames.values())
                    - min(t for t, _ in update.frames.values()),
                    "kida_ms": update.render_ns / 1e6,
                    "bytes": len(body) * viewers,
                    "digest": sha256(body).hexdigest(),
                }
            )
    return samples


def summarize(samples):
    times = sorted(s["last_ms"] for s in samples)
    return {
        "last_p50_ms": median(times),
        "last_p95_ms": times[math.ceil(0.95 * len(times)) - 1],
        "server_p50_ms": median(s["server_ms"] for s in samples),
        "kida_p50_ms": median(s["kida_ms"] for s in samples),
        "renders": sum(s["renders"] for s in samples),
        "encodes": sum(s["encodes"] for s in samples),
        "handoffs": sum(s["handoffs"] for s in samples),
        "spread_p50_ms": median(s["spread_ms"] for s in samples),
        "bytes": sum(s["bytes"] for s in samples),
    }


def compare(browser, report):
    report["chromium"] = browser.version
    for n in report["viewers"]:
        runs = []
        report["runs"][str(n)] = runs
        reference = None
        for i in range(report["repeats"]):
            modes = report["modes"]
            offset = i % len(modes)
            order = modes[offset:] + modes[:offset]
            if len(modes) > 2 and (i // len(modes)) % 2:
                order.reverse()
            for mode in order:
                samples = trial(browser, n, mode, report["steps"], report["rich"])
                digests = [s["digest"] for s in samples]
                if reference is None:
                    reference = digests
                assert digests == reference, "SSE output differs between trials"
                runs.append({"mode": mode, "repeat": i, "samples": samples})
        summary = {
            mode: summarize([s for r in runs if r["mode"] == mode for s in r["samples"]])
            for mode in report["modes"]
        }
        report["summary"][str(n)] = summary
        print(n, json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".benchmarks/burrow-fanout.json"))
    parser.add_argument("--viewers", type=int, nargs="+", default=[1, 4, 16, 64])
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--rich", action="store_true", help="Render note metadata and tag links")
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["private", "shared", "frame", "direct"],
        default=["private", "shared"],
        help="private, shared HTML, shared frame or shared frame with direct delivery",
    )
    args = parser.parse_args()
    if len(set(args.modes)) != len(args.modes) or len(set(args.viewers)) != len(args.viewers):
        parser.error("Use unique modes and viewer counts")
    if min(*args.viewers, args.steps, args.repeats) < 1:
        parser.error("Expected positive counts")
    if (
        sys.version_info[:2] != (3, 14)
        or not sysconfig.get_config_var("Py_GIL_DISABLED")
        or sys._is_gil_enabled()
    ):
        parser.error("Run with PYTHON_GIL=0 on CPython 3.14t")
    report: dict[str, Any] = {
        "schema": 2,
        "modes": args.modes,
        "rich": args.rich,
        "source": _source_revision(),
        "environment": environment_metadata(),
        "sqlite": sqlite3.sqlite_version,
        "htmx": HTMX_GA,
        "steps": args.steps,
        "repeats": args.repeats,
        "viewers": args.viewers,
        "rows": WINDOW.limit,
        "frames_per_context": GROUP,
        "runs": {},
        "summary": {},
        "complete": False,
    }
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                compare(browser, report)
            finally:
                browser.close()
        assert not sys._is_gil_enabled()
        report["complete"] = True
    except Exception as exc:
        report["failure"] = repr(exc)
        raise
    finally:
        write_report(report, args.output)


if __name__ == "__main__":
    main()
