<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: benchmarks
Keep performance workloads, artifacts, comparisons, and claims reproducible, timestamped, versioned, and appropriately caveated.
## Protects
- Core benchmark outputs remain reproducible, versioned, failure-preserving, and explicit about Python GIL mode. `uv run pytest tests/test_benchmarks_core.py -q` (`benchmark-contract`)
## Guardrails
- Synthetic results are not presented as production throughput.
- Fast-path changes carry before/after evidence or explicit no-impact rationale.
- Do not compare mismatched workloads or client limits.
## Owns
- **tests:** `tests/test_benchmarks_core.py`
- **code:** `benchmarks/`
- **docs:** `benchmarks/README.md`, `docs/benchmark-*.md`
