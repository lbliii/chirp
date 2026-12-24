<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->

# Agent Constitution — Chirp

Start with this file and the nearest scoped map.
Factory workflow: [contributor factory guide](docs/contributor-factory.md).
Do not open `.stewards/PROTOCOL.md` or `.stewards/manifest.toml` unless the task is an explicit review/audit or steward-network maintenance.

## Commands

- `make preflight` — ruff, format, first-party import boundaries, the internal-import ratchet, ty, and public-API invariants.
- `uv run pytest tests/test_lazy_imports.py tests/test_public_api_docs.py -q` (`public-contract`)
- `uv run pytest tests/contracts -q` (`contract-suite`)
- `uv run ty check src/chirp/` (`ty`)
- `uv run pytest tests/stewards -q` (`steward-tools`)
- `uv run ruff check .` (`ruff`)
- `uv run ruff format . --check` (`format`)
- `uv run python scripts/check_dependency_imports.py` (`dependency-imports`)
- `uv run python scripts/check_internal_imports.py` (`internal-imports`)
- `python .stewards/verify.py --coverage`

## Gotchas

- Do not take, implement, close, or batch-plan issues labeled `good first issue` or titled `[GF]`.
- Maintainer selection uses `scripts/backlog.py next` and `scripts/backlog.py explain N`; it is read-only and `ready` is leaf-only.
- Behavioral issue closure needs `@pytest.mark.issue(N)` or an explicit `Acceptance #N: n/a (<reason>)` receipt.
- Generated output under `site/public/` and `site/.bengal/` is not source-of-truth.
- For htmx, OOB, Suspense, SSE, or shell failures, use Chirp DevTools (`debug=True`, Ctrl+Shift+D, `window.ChirpHtmxDebug`) before guessing.
- No silent except, unexplained type-ignore, vague error, or adjacent refactor unless it is the fix.
- Ask before a public contract, compatibility promise, or safety boundary changes.
- Irreversible actions, external writes, and publication need explicit authority.
- Typed return values and named blocks are the architecture; see README.md `one-template/named-block render surface`.
- Principles: `docs/PRODUCT.md`, `docs/DESIGN.md`, `SECURITY.md`. Verify skill: `.cursor/skills/verify-chirp/SKILL.md` (Codex symlink at `.agents/skills/verify-chirp`).
