"""Synthetic SQLite watched-read comparison, excluding transport and subscriber fanout.

Run: .venv/bin/python -m benchmarks.burrow --workers 1,2,4 --output /tmp/burrow.json

Each worker owns a loop and one Database on the same WAL file. Four partitions
split evenly across workers keep total work fixed. One refresh per burst of
autocommitted edits, shared across subscribers. All paths reuse equal outputs.
The prepared control prebinds the same Shape and
runs its unconditional query in a single worker call, without triggers.
The baseline knows the writer's partition and columns. Burrow polls the same
partition even for unrelated edits. No path polls idle partitions.

Set BURROW_BENCH_LIMIT for a different window size (default 50).
One untimed mixed round primes imports and caches. Fixture creation is excluded.
Setup includes migration, connections, validation
and first render. Write time sums worker durations (including lock waits), so
can exceed wall time. Counts and elapsed time exclude initial reads and renders.
"""

import argparse
import asyncio
import json
import os
import sqlite3
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from typing import Any

from kida import Environment

from benchmarks.core import environment_metadata, write_report
from benchmarks.pelt import _source_revision, parse_concurrency
from chirp.data import Database, Shape, shape
from chirp.data._burrow import Burrow, Window
from chirp.data._mapping import map_rows
from chirp.data.shapes import _bind_params, _compiled_statement, _meta

MODES = ("baseline", "prepared", "burrow")
PARTITIONS = 4
ROWS = 1000
LIMIT = int(os.environ.get("BURROW_BENCH_LIMIT", "50"))
if not 1 <= LIMIT < ROWS:
    raise ValueError("BURROW_BENCH_LIMIT must be between 1 and 999")
WINDOW = Window("notes", "tenant", "room", ("id", "body"), limit=LIMIT)
TEMPLATE = """{% block feed %}<ol>{% for note in notes %}
<li id="note-{{ note.id }}">{{ note.body }}</li>{% end %}</ol>{% end %}"""
# Each string is one burst. H = in window, C = old row, U = unrelated column.
PATTERNS = {
    "mixed": ("H", "C", "U", "C", "HC", "C", "H", "U", "CC", "C"),
    "mostly_cold": ("H",) + ("C",) * 9,
    "hot": ("H",) * 10,
}


@shape(WINDOW.sql, scope=WINDOW.tenant)
@dataclass(frozen=True, slots=True)
class Note:
    id: int
    body: str


class MeasuredDatabase(Database):
    """Count actual projection and revision reads after setup."""

    projection_reads = 0
    point_reads = 0
    version_reads = 0

    def _log_query(self, sql: str, params: Sequence[Any], elapsed: float) -> None:
        if sql.startswith("SELECT id, body FROM notes "):
            if ":item" in sql:
                self.point_reads += 1
            else:
                self.projection_reads += 1
        elif sql.startswith("SELECT revision, touched, run_base, patchable FROM "):
            self.version_reads += 1
        super()._log_query(sql, params, elapsed)


def _seed(path: Path) -> None:
    db = sqlite3.connect(path)
    try:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE notes(id INTEGER PRIMARY KEY, tenant INTEGER NOT NULL,
                room INTEGER NOT NULL, body TEXT NOT NULL, views INTEGER DEFAULT 0);
            CREATE INDEX latest ON notes(tenant, room, id DESC);
        """)
        db.executemany(
            "INSERT INTO notes(id, tenant, room, body) VALUES (?, 1, ?, ?)",
            ((i + 1, i // ROWS, f"Note {i + 1}") for i in range(PARTITIONS * ROWS)),
        )
        db.commit()
    finally:
        db.close()


@dataclass
class WorkerResult:
    start: float
    end: float
    writes_s: float
    counts: Counter[str]
    html: dict[int, list[str]]


def _prepared(db: MeasuredDatabase, room: int):
    sql, params = _bind_params(
        _compiled_statement(_meta(Note)), "sqlite", {"scope": 1, "partition": room}
    )

    def read(conn: sqlite3.Connection):
        start = perf_counter()
        records = [dict(row) for row in conn.execute(sql, params)]
        db._log_query(sql, params, perf_counter() - start)
        return tuple(map_rows(Note, records))

    async def fetch():
        async with db._connection() as connection:
            return await connection.read_snapshot(read)

    return fetch


async def _worker(
    url: str, rooms: range, bursts: tuple[str, ...], mode: str, ready: Barrier
) -> WorkerResult:
    watched = mode == "burrow"
    db = MeasuredDatabase(url, pool_size=1)
    async with db:
        template = Environment().from_string(TEMPLATE)
        controls = {}
        watches = {}
        previous = {}
        html = {}
        for room in rooms:
            if watched:
                watches[room] = await Burrow.open(db, WINDOW, Note, tenant=1, partition=room)
                rows = (await watches[room].refresh()).rows
            elif mode == "prepared":
                controls[room] = _prepared(db, room)
                rows = await controls[room]()
            else:
                rows = tuple(await Shape.fetch(Note, db, scope=1, partition=room))
            previous[room] = rows
            html[room] = [template.render_block("feed", {"notes": rows})]
            if html[room][0].count("<li ") != WINDOW.limit:
                raise AssertionError("Incomplete initial feed")

        db.projection_reads = db.version_reads = db.point_reads = 0
        counts = Counter(renders=0, writes=0)
        writes_s = 0.0
        ready.wait(timeout=15)
        start = perf_counter()
        for step, burst in enumerate(bursts):
            for room in rooms:
                t0 = perf_counter()
                for offset, edit in enumerate(burst):
                    newest = (room + 1) * ROWS
                    if edit == "U":
                        await db.execute("UPDATE notes SET views=views+1 WHERE id=?", newest)
                    else:
                        row = (
                            newest - step % WINDOW.limit
                            if edit == "H"
                            else newest - ROWS + 1 + (step + offset) % (ROWS - WINDOW.limit)
                        )
                        await db.execute(
                            "UPDATE notes SET body=? WHERE id=?", f"Edit {step}.{offset}", row
                        )
                writes_s += perf_counter() - t0
                counts["writes"] += len(burst)
                if watched:
                    snapshot = await watches[room].refresh()
                    rows = snapshot.rows
                    counts[snapshot.decision] += 1
                elif burst == "U":
                    rows = previous[room]
                elif mode == "prepared":
                    rows = await controls[room]()
                else:
                    rows = tuple(await Shape.fetch(Note, db, scope=1, partition=room))
                changed = rows is not previous[room] if watched else rows != previous[room]
                if changed:
                    html[room].append(template.render_block("feed", {"notes": rows}))
                    previous[room] = rows
                    counts["renders"] += 1
                else:
                    html[room].append(html[room][-1])
        end = perf_counter()
        counts.update(
            projection_reads=db.projection_reads,
            point_reads=db.point_reads,
            rows_loaded=db.projection_reads * WINDOW.limit + db.point_reads,
            version_reads=db.version_reads,
        )
        return WorkerResult(start, end, writes_s, counts, html)


def _run_worker(
    url: str, rooms: range, bursts: tuple[str, ...], mode: str, ready: Barrier
) -> WorkerResult:
    return asyncio.run(_worker(url, rooms, bursts, mode, ready))


def _trial(
    workers: int, bursts: tuple[str, ...], mode: str
) -> tuple[dict[str, Any], dict[int, list[str]]]:
    watched = mode == "burrow"
    with TemporaryDirectory() as folder, ThreadPoolExecutor(max_workers=workers) as pool:
        path = Path(folder) / "feed.sqlite"
        _seed(path)
        setup = perf_counter()
        if watched:
            db = sqlite3.connect(path)
            try:
                db.executescript(WINDOW.migration())
            finally:
                db.close()
        ready = Barrier(workers)
        futures = [
            pool.submit(
                _run_worker,
                f"sqlite:///{path}",
                range(i, PARTITIONS, workers),
                bursts,
                mode,
                ready,
            )
            for i in range(workers)
        ]
        results = [future.result() for future in futures]
    start = min(r.start for r in results)
    counts = Counter[str]()
    html = {}
    for result in results:
        counts.update(result.counts)
        html.update(result.html)
    if counts["version_reads"] != (len(bursts) * PARTITIONS if watched else 0):
        raise AssertionError("Expected one version query per watched refresh")
    if counts["projection_reads"] + counts["point_reads"] < counts["renders"]:
        raise AssertionError("Missing projection query measurements")
    for room in range(PARTITIONS):
        for step, burst in enumerate(bursts):
            if ("H" in burst) != (html[room][step] != html[room][step + 1]):
                raise AssertionError(f"Unexpected HTML change at room {room}, burst {step}")
    return {
        "setup_ms": 1000 * (start - setup),
        "elapsed_ms": 1000 * (max(r.end for r in results) - start),
        "worker_write_ms": 1000 * sum(r.writes_s for r in results),
        **counts,
    }, html


def _compare(workers: int, name: str, cycles: int, repeats: int) -> dict[str, Any]:
    bursts = PATTERNS[name] * cycles
    samples = []
    for repeat in range(repeats):
        order = tuple(permutations(MODES))[repeat % 6]
        pair = {}
        outputs = {}
        for mode in order:
            pair[mode], outputs[mode] = _trial(workers, bursts, mode)
        if not outputs["baseline"] == outputs["prepared"] == outputs["burrow"]:
            raise AssertionError(f"HTML differs for {name}, {workers} workers, repeat {repeat}")
        samples.append({"order": order, **pair})
    return {
        "workload": name,
        "workers": workers,
        "bursts": len(bursts) * PARTITIONS,
        "html_equal": True,
        "median_elapsed_ms": {
            mode: median(pair[mode]["elapsed_ms"] for pair in samples) for mode in MODES
        },
        "samples": samples,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=parse_concurrency, default=(1,), help="1,2,4")
    parser.add_argument("--cycles", type=int, default=5, help="ten bursts per cycle per partition")
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.cycles < 1 or args.repeats < 1 or any(PARTITIONS % n for n in args.workers):
        parser.error("Use positive cycles and repeats, workers must divide four partitions")
    _compare(1, "mixed", cycles=1, repeats=1)
    report = {
        "schema_version": 2,
        "suite": "chirp-burrow",
        "scope": __doc__,
        "environment": {**environment_metadata(), "sqlite": sqlite3.sqlite_version},
        "source": _source_revision(),
        "config": {
            "cycles": args.cycles,
            "repeats": args.repeats,
            "workers": args.workers,
            "partitions": PARTITIONS,
            "rows_per_partition": ROWS,
            "limit": WINDOW.limit,
            "patterns": PATTERNS,
        },
        "results": [
            _compare(n, name, args.cycles, args.repeats) for n in args.workers for name in PATTERNS
        ],
    }
    if args.output:
        write_report(report, args.output)
    else:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
