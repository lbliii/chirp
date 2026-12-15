"""Local transport snapshot. Run in Chirp with PYTHONPATH pointing to Pounce's src.

One real htmx document and SSE socket per viewer. Every mode uses direct
Burrow delivery. The only variable is the Pounce HTTP/1 transport strategy.
"""

import argparse
import asyncio
import json
import math
import sys
import sysconfig
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, thread_time_ns
from typing import Any
from unittest.mock import patch

from playwright.sync_api import Browser, sync_playwright
from pounce._response_frame import ChunkedSSE
from pounce.asgi import bridge
from pounce.asgi._fanout import SSEFanout
from pounce.testing import TestServer

from benchmarks.burrow_fanout import GROUP, RICH, SOURCE, WARM, WINDOW, Update, application, drive
from benchmarks.core import environment_metadata, write_report
from benchmarks.pelt import _source_revision
from tests.helpers.htmx_browser import HTMX_GA

MODES = ("ordinary", "reuse", "batch", "verified")


@dataclass
class Transport:
    cpu_start: int
    bodies: list[bytes] = field(default_factory=list)
    sockets: set[int] = field(default_factory=set)
    flushes: list[int] = field(default_factory=list)
    first: int = 0
    last: int = 0


def trial(browser: Browser, n: int, mode: str, steps: int, rich: bool):
    updates: list[Update] = []
    records: list[Transport] = []
    group: SSEFanout | None = None
    write = asyncio.StreamWriter.write
    flush = SSEFanout._flush

    def measured_write(writer, raw):
        write(writer, raw)
        if records and b"\r\ndata: <hx-partial " in raw:
            current = records[-1]
            current.bodies.append(raw)
            current.sockets.add(id(writer))
            if len(current.bodies) == 1:
                current.first = perf_counter_ns()
            if len(current.bodies) == n:
                current.last = perf_counter_ns()

    def measured_flush(owner):
        if records:
            records[-1].flushes.append(len(owner._pending))
        flush(owner)

    def bind_transport():
        nonlocal group
        if group is None:
            group = SSEFanout(
                batch=mode == "batch", framer=ChunkedSSE if mode == "verified" else None
            )
        return group.bind()

    async def mounted(scope, receive, send):
        if scope.get("method") == "POST":
            records.append(Transport(thread_time_ns()))
        return await app(scope, receive, send)

    with (
        TemporaryDirectory() as tmp,
        patch.object(asyncio.StreamWriter, "write", measured_write),
        patch.object(SSEFanout, "_flush", measured_flush),
    ):
        app = application(
            Path(tmp) / "live.db",
            "direct",
            n,
            updates,
            RICH if rich else SOURCE,
            transport=bind_transport if mode != "ordinary" else None,
        )
        with TestServer(mounted, compression=False, worker_mode="async") as server:
            # An extra POST closes the last CPU interval. Include sender
            # resumptions after the final write and before the next edit.
            times = drive(browser, server.url, n, steps + 1)

    samples = []
    for step, (update, r, elapsed) in enumerate(zip(updates, records, times, strict=True)):
        assert len(r.sockets) == n, (len(r.sockets), n)
        assert len(r.bodies) == n
        assert update.handoffs == 0
        assert set(update.frames) == set(range(n))
        assert all(update.checks[i] >= 2 for i in range(n))
        assert len({id(data) for _, data in update.frames.values()}) == 1
        body = update.frames[0][1]
        expected = f"{len(body):x}\r\n".encode() + body + b"\r\n"
        assert all(chunk == expected for chunk in r.bodies)
        buffers = len({id(chunk) for chunk in r.bodies})
        assert buffers == (n if mode == "ordinary" else 1), buffers
        assert sum(r.flushes) == (n if mode == "batch" else 0), r.flushes
        assert min(elapsed) > 0
        if WARM <= step < WARM + steps:
            samples.append(
                {
                    "last_ms": max(elapsed),
                    "dom_ms": elapsed,
                    "server_ms": (r.last - update.started) / 1e6,
                    "spread_ms": (r.last - r.first) / 1e6,
                    "cpu_ms": (records[step + 1].cpu_start - r.cpu_start) / 1e6,
                    "checks": sum(update.checks.values()),
                    "writes": len(r.bodies),
                    "buffers": buffers,
                    "batches": r.flushes,
                    "wire_bytes": n * len(expected),
                    "digest": sha256(expected).hexdigest(),
                }
            )
    return samples


def summarize(samples):
    times = sorted(s["last_ms"] for s in samples)
    return {
        "last_p50_ms": median(times),
        "last_p95_ms": times[math.ceil(0.95 * len(times)) - 1],
        "server_p50_ms": median(s["server_ms"] for s in samples),
        "spread_p50_ms": median(s["spread_ms"] for s in samples),
        "cpu_p50_ms": median(s["cpu_ms"] for s in samples),
        "deliveries_per_loop_cpu_second": 1000
        * sum(s["writes"] for s in samples)
        / sum(s["cpu_ms"] for s in samples),
        "writes": sum(s["writes"] for s in samples),
        "buffers": sum(s["buffers"] for s in samples),
        "flushes": sum(len(s["batches"]) for s in samples),
        "bytes": sum(s["wire_bytes"] for s in samples),
    }


def compare(browser: Browser, report: dict):
    report["chromium"] = browser.version
    for n in report["viewers"]:
        runs = []
        report["runs"][str(n)] = runs
        reference = None
        for i in range(report["repeats"]):
            modes = report["modes"]
            offset = i % len(modes)
            order = modes[offset:] + modes[:offset]
            if (i // len(modes)) % 2:
                order = order[::-1]
            for mode in order:
                samples = trial(browser, n, mode, report["steps"], report["rich"])
                digests = [s["digest"] for s in samples]
                if reference is None:
                    reference = digests
                assert digests == reference
                runs.append({"mode": mode, "repeat": i, "samples": samples})
        result = {
            m: summarize([s for r in runs if r["mode"] == m for s in r["samples"]])
            for m in report["modes"]
        }
        report["summary"][str(n)] = result
        print(n, json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".benchmarks/burrow-transport.json"))
    parser.add_argument("--viewers", type=int, nargs="+", default=[1, 4, 16, 64, 128])
    parser.add_argument("--steps", type=int, default=25)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--modes", choices=MODES, nargs="+", default=MODES)
    parser.add_argument("--rich", action="store_true")
    args = parser.parse_args()
    if len(set(args.modes)) != len(args.modes):
        parser.error("Use distinct transport modes")
    if min(*args.viewers, args.steps, args.repeats) < 1 or len(set(args.viewers)) != len(
        args.viewers
    ):
        parser.error("Use positive counts and unique viewer sizes")
    if (
        sys.version_info[:2] != (3, 14)
        or not sysconfig.get_config_var("Py_GIL_DISABLED")
        or sys._is_gil_enabled()
    ):
        parser.error("Use CPython 3.14t with PYTHON_GIL=0")
    root = Path(bridge.__file__).resolve().parent
    report: dict[str, Any] = {
        "schema": 2,
        "modes": args.modes,
        "source": _source_revision(),
        "environment": environment_metadata(),
        "pounce_files": {
            f: sha256((root / f).read_bytes()).hexdigest()
            for f in ("bridge.py", "_fanout.py", "../protocols/h1.py", "../_response_frame.py")
        },
        "htmx": HTMX_GA,
        "steps": args.steps,
        "repeats": args.repeats,
        "rich": args.rich,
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
