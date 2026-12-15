# Release Policy

Chirp is pre-1.0, but application authors should still be able to trust minor releases. The rules
below make release changes explicit without pretending the public surface is frozen forever.

## Versioning

- Patch releases fix bugs, docs, examples, and dependency floors without changing intended public
  behavior.
- Minor releases may add stable or provisional API and may adjust provisional shapes when the
  contract improves.
- Breaking changes to stable API require a changelog entry and a migration note.

## API Tiers

The blessed import path is `from chirp import ...`. Top-level exports are classified in
`docs/public-api.md` and tested against `chirp.__all__`.

| Tier | Promise |
|------|---------|
| Stable | Intended for application code. Breaking changes need deprecation first unless there is a security or data-loss class bug. |
| Provisional | Supported, documented when useful, but still settling before 1.0. Changes still need changelog coverage. |
| Debug / advanced | Available for diagnostics and framework tooling. Prefer stable return types and app methods for normal apps. |
| Internal | Anything not exported from `chirp.__all__`. No compatibility promise. |

## Deprecations

Stable API deprecations use `DeprecationWarning` and should stay in place for at least one minor
release before removal. The warning message should name the replacement and, when useful, the
guide or changelog entry that explains the migration.

Provisional API may move faster, but removals still need a changelog entry. If a provisional
change can corrupt rendered UI or hide a contract failure, prefer a compatibility shim for one
minor release.

## Release Gates

Before cutting a release:

```bash
uv run ruff check .
uv run ruff format . --check
uv run ty check src/chirp/
uv run pytest tests/ -q --tb=short --timeout=60 -m "not slow"
uv run pytest examples/ -q --tb=short --timeout=60 -m "not slow"
uv run python -m benchmarks.core --iterations 250 --route-count 100 \
  --output .benchmarks/core-latest.json
uv run towncrier build --version <version> --draft
uv build
```

Compile the changelog only at release time:

```bash
uv run towncrier build --version <version> --yes
```

The benchmark artifact is release evidence, not a marketing claim. Public release notes should
say "synthetic benchmarks" or "internal regression workloads" unless they are backed by a
separate production-like benchmark plan.

## Desktop distribution

`desktop/` is the `chirp-perch` distribution (Perch). Its version is the same
number as `bengal-chirp` in the root `pyproject.toml`. `make build` writes the
Chirp sdist and wheel to `dist/` and the desktop sdist and wheel to
`dist-desktop/`. The release workflow builds both and uploads the desktop
artifacts separately.

PyPI Trusted Publishing for this repository is registered for `bengal-chirp`
only. The publish job uploads `dist/` and does not upload `dist-desktop/`.
Publishing `chirp-perch` waits until that project is registered. The
package is still part of the release: it is built from the same commit and
carries the same version.

## Furatena Compatibility Canary

Published releases also run an advisory downstream canary against repository
`lbliii/furatena` at revision `49ebea7cfd484034d800d8ac5b47bd068ea6d84e`. The release workflow
installs Furatena from its committed `uv.lock`, force-installs the built Chirp wheel and Pounce 0.11.1
without further dependency resolution, verifies Chirp imports from that environment, and runs an 11-test slice
covering navigation, search, narrow htmx/OOB responses, SSE, static assets and mounts, static
export, and structured checks.

The canary runs alongside PyPI publication and is deliberately non-blocking. Its result is release
evidence: a failure must be triaged and recorded, but it does not stop the already-published release.
The workflow summary separates the likely ownership boundary:

- Checkout, missing secret, or revision mismatch: Chirp release-harness owner.
- Locked dependency installation: Furatena owner, with the pinned lockfile as evidence.
- Wheel installation or provenance assertion: Chirp packaging owner.
- Compatibility-test failure: Chirp and Furatena owners compare the pinned suite with the last
  released Chirp wheel before assigning the regression.

At this pin, an unset `FURA_HTMX_PREVIEW` is the consumer default and serves
self-hosted htmx 4.0.2. The rollback arm sets `FURA_HTMX_PREVIEW=2.0.10` for the
test process. Furatena passes that choice to `AppConfig` as `htmx_version`, so
the canary does not monkeypatch the constructor. The consumer-default arm
measures the pinned app as shipped. The rollback arm repeats the same tests
against the same wheel.
[Managed htmx migration](htmx4-rollout.md)

`FURATENA_CANARY_TOKEN` must be a fine-grained token with read-only Contents access to the
Furatena repository. Rotate it under the normal repository-secret policy. Review the pin and test
slice before every Chirp minor release, whenever Furatena changes its lockfile or framework-facing
test surface, and at least quarterly. Pin updates should be isolated, explain the compatibility
delta, and pass once with the current released wheel before becoming release evidence.
