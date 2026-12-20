# Docs serving audit

On 2026-12-20 UTC the largest improvement was the 93 KB article fragment.
Median time fell from 0.709 to 0.085 ms. Both fragment bodies matched their
baseline SHA-256 digests. Full pages grew by about 5.3 KB each with the HTML
shell, framework scripts and explicit link swaps.

| Datadog Agent article | Response | Before median (ms) | After median (ms) | Before p95 (ms) | After p95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: |
| architecture | HTML | 0.370 | 0.292 | 0.389 | 0.336 |
| architecture | fragment | 0.130 | 0.040 | 0.144 | 0.047 |
| guide/private-link | HTML | 1.029 | 0.418 | 1.097 | 0.436 |
| guide/private-link | fragment | 0.709 | 0.085 | 0.765 | 0.097 |

## Reproduce

Run the same script with each revision's installed Chirp, alternating baseline
and candidate in fresh processes. The baseline was upstream main at
`d5c91f69`. Both used macOS arm64, free-threaded CPython 3.14.8 with the GIL
off, Kida 0.16.0 and Patitas 0.4.0. The read-only English Agent directory
contained 124 Markdown files. Supply an existing copy as `AGENT_DIR`.

```sh
python benchmarks/bench_docs_serving.py "$AGENT_DIR" architecture guide/private-link
```

For a smaller local smoke check without external data, run
`python benchmarks/bench_docs_serving.py examples/standalone/docs_site/content getting-started/intro`.

Each row reports the median of three runs for each statistic. Each run
checks the response, warms up with five more requests, then times 100
sequential TestClient requests per case. The script fails on a non-200 or
unstable body. Check the emitted digests across runs as well. The test
isolates warm ASGI handling with autodoc and tools disabled. It excludes
startup, network transfer, browser rendering and concurrent load. Other
local jobs were active, so absolute times can vary.

The live handler reads the startup snapshot directly on the event loop.
Only static export prepares search metadata. Full-text queries still scan
the collection on a worker and are outside this timing.
