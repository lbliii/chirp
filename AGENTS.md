<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->

# Agent Constitution — Chirp

Start with this file and the nearest scoped maps for the affected paths.
Open the [contributor factory guide](docs/contributor-factory.md) when you need the workflow for discovery, delegation, independent review, or behavioral proof.
Do not open `.stewards/PROTOCOL.md` or `.stewards/manifest.toml` unless the task is an explicit review/audit or steward-network maintenance.

## Pillars

- Chirp is hypermedia-native: typed return values connect server-rendered HTML to browser behavior without a parallel SPA or JSON architecture.
- One template with named blocks serves full pages, htmx fragments, OOB updates, Suspense chunks, streaming HTML, and SSE payloads.
- The public `from chirp import ...` surface, AppConfig, CLI, docs, examples, scaffolds, tests, and changelog move together.
- Visible HTML corruption fails loud through rendering errors, app.check(), focused contract tests, and actionable diagnostics.
- Optional extras remain optional, and shared runtime state is frozen, request-scoped, single-owner, or explicitly lock-guarded for free-threaded Python.

## Search Discipline

- Read the nearest scoped map before exploring its area. Start with the file, symbol, or public entry point named in the task.
- When a graph for the current source revision can narrow the search, try `python scripts/source_map.py neighbors FILE` with optional `--symbol NAME`. Confirm leads in source and matched tests. Use scoped source search when the graph is absent, stale, or unhelpful.
- For suspected import cycles or startup import regressions, inspect ancestor package initializers, the target's module-level imports, and the relevant repository-local edges. Follow imports that execute during startup, including any in class bodies. Skip deferred function bodies and TYPE_CHECKING-only imports.

## Operating Rules

- Establish intended behavior, affected paths, and matched proof before delegating a bounded implementation. Give each delegated change a single owner and avoid overlapping edits.
- Use a fresh goldfish reviewer before implementation when a consequential decision could be lost in a handoff. See the contributor factory guide for what to share and how to check the result.
- Return the diff and exact proof to an independent reviewer. When the same error recurs, propose a focused test, steward-map update, or guide correction with evidence.
- Do not take, implement, close, or batch-plan issues labeled `good first issue` or titled `[GF]`; they are reserved for external contributors.
- The live GitHub issue graph is authoritative for active work, hierarchy, and blockers; roadmap prose, labels, markdown checklists, branches, and PR mentions do not replace native parent/sub-issue relationships.
- For maintainer selection use `scripts/backlog.py next` and `scripts/backlog.py explain N`; selection is read-only, `ready` is leaf-only, and every unblocked parent reaches a ready leaf.
- Backlog triggers retain their meaning: survey is read-only; next recommends; groom reconciles; cut decomposes into native sub-issues; reconcile verifies shipped behavior before closing.
- `ask stewards`, `bugbash`, `review swarm`, `steward synthesis`, `audit docs`, `content audit`, and `accuracy pass` are explicit review triggers: open the protocol, consult independent affected maps, preserve dissent, and synthesize with evidence.
- Behavioral issue closure needs `@pytest.mark.issue(N)` traceability or an explicit `Acceptance #N: n/a (<reason>)` receipt.
- Generated output under `site/public/` and `site/.bengal/` is not source-of-truth; edit source content/config and build or record a no-build rationale.
- Before finalizing agent-authored public files, remove customer names, private people or project names, private quotes, endpoints, and internal scale or cost figures.
- For htmx, OOB, Suspense, SSE, or shell failures, use Chirp DevTools (`debug=True`, Ctrl+Shift+D, `window.ChirpHtmxDebug`) before guessing.
- No silent except, unexplained type-ignore, vague error, speculative config, undocumented public behavior, or adjacent refactor unless it is the fix.
- Chirp Desktop macOS signing, notarization, secrets, and `desktop-v*` releases are documented in [prototypes/chirp_desktop/RELEASING.md](prototypes/chirp_desktop/RELEASING.md).

## Protects (constitution)

| Invariant | Sev | Backing | Proof / anchor |
| --- | --- | --- | --- |
| The blessed public imports remain lazy, classified, and documented. | P0 | machine-backed | `uv run pytest tests/test_lazy_imports.py tests/test_public_api_docs.py -q` (`public-contract`) |
| app.check() contract rules retain end-to-end broken-app coverage. | P0 | machine-backed | `uv run pytest tests/contracts -q` (`contract-suite`) |
| The shipped source tree remains clean under Chirp's Python 3.14 Ty contract. | P1 | machine-backed | `uv run ty check src/chirp/` (`ty`) |
| Generated maps fail validation when stale, evidence-rotted, uncovered, over budget, or falsely wired to checks. | P1 | machine-backed | `uv run pytest tests/stewards -q` (`steward-tools`) |
| Repository source, tests, examples, scripts, and governance tooling remain Ruff-clean. | P1 | machine-backed | `uv run ruff check .` (`ruff`) |
| Repository Python formatting remains stable under Ruff. | P1 | machine-backed | `uv run ruff format . --check` (`format`) |
| Typed return values and named blocks remain the architecture rather than a parallel SPA or JSON response layer. | P0 | manual | README.md · `one-template/named-block render surface` |

## Stop & Ask

- Proceed within the accepted scope, including safe investigation and verification. Pause the affected work when a consequential product decision remains open or new evidence conflicts with accepted intent. Ask for the smallest decision that lets work proceed.
- Ask before expanding the brief to change a public contract, compatibility promise, or safety boundary. Settle open API decisions before implementing or documenting the affected contract.
- If a reported failure cannot be reproduced and the available evidence cannot establish the behavior or support a fix, ask for the missing evidence. Continue independent investigation and checks where possible.
- Obtain explicit authority for irreversible actions, external writes, and publication. Refer maintainer-only backlog decisions to a maintainer.

## Done Criteria

- Run `uv run ruff check .` and `uv run ruff format . --check` (or record a justified narrower docs-only check).
- Run `uv run ty check src/chirp/` when Python source or public typing changes.
- Run `uv run poe check-dependency-imports` when imports from first-party dependencies change.
- Run the narrowest relevant pytest targets first and `uv run pytest` for release-class changes; code coverage remains at least 80 percent.
- Verify render and hypermedia changes through the affected public entry point. Cover htmx and plain requests, missing blocks, sync and async paths, malformed forms, environment posture, and optional dependencies where relevant.
- For sync fast-path changes, measure the affected path against its baseline.
- Public behavior moves with docs, examples, scaffolds/templates, benchmarks or no-impact rationale, and a changelog fragment when required.
- Every accepted steward finding names proof and collateral or an explicit no-impact reason; user-facing errors name the surface to fix.

---

For an explicit review or audit, use the [steward protocol](.stewards/PROTOCOL.md).
For steward maintenance, use the [ownership manifest](.stewards/manifest.toml) and run `python .stewards/verify.py --coverage`.
