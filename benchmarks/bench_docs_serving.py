"""Warm local ASGI DocsPlugin timings. Pass a Markdown directory and relative slug(s).

Run unchanged against each checkout, e.g.
    python benchmarks/bench_docs_serving.py examples/standalone/docs_site/content getting-started/intro

Sequential TestClient latency includes HTTP dispatch and rendering, without sockets.
"""

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from time import perf_counter_ns

from chirp import App, AppConfig
from chirp.docs import DocsPlugin
from chirp.testing import TestClient


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("content", type=Path)
    parser.add_argument("slug", nargs="+")
    args = parser.parse_args()
    app = App(AppConfig(template_dir=str(args.content), debug=False))
    app.mount("/docs", DocsPlugin(args.content, autodoc=False, tools=False))
    print(
        json.dumps(
            {
                "at": datetime.now(UTC).isoformat(),
                "python": sys.version,
                "gil": sys._is_gil_enabled(),
                "versions": {p: version(p) for p in ("bengal-chirp", "kida-templates", "patitas")},
                "files": sum(1 for _ in args.content.rglob("*.md")),
            }
        )
    )
    async with TestClient(app) as client:
        for slug in args.slug:
            for fragment in (False, True):
                headers = {"HX-Request": "true"} if fragment else {}
                path = f"/docs/{slug}"
                expected = await client.get(path, headers=headers)
                if expected.status != 200:
                    raise RuntimeError(f"{path} returned {expected.status}")
                samples = []
                for i in range(105):
                    start = perf_counter_ns()
                    response = await client.get(path, headers=headers)
                    elapsed = perf_counter_ns() - start
                    if response.status != expected.status or response.body != expected.body:
                        raise RuntimeError(f"Unstable response for {path}")
                    if i >= 5:
                        samples.append(elapsed / 1e6)
                print(
                    json.dumps(
                        {
                            "path": path,
                            "fragment": fragment,
                            "bytes": len(expected.body),
                            "sha256": hashlib.sha256(expected.body).hexdigest(),
                            "median_ms": statistics.median(samples),
                            "p95_ms": sorted(samples)[94],
                        }
                    )
                )


if __name__ == "__main__":
    asyncio.run(main())
