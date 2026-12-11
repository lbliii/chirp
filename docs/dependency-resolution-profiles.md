# Dependency resolution profiles

Maintained consumer surface for the supported dependency resolution matrix
defined by [decision #908](../plan/drafted/decision-908-dependency-resolution-profiles.md)
(parent epic [#899](https://github.com/lbliii/chirp/issues/899)).

Chirp supports a **finite** set of named profiles. Profiles are not a Cartesian
product of extras × groups × Python builds. Adding a profile requires a new
decision leaf.

## Fresh-environment proof (#910)

Every supported profile is proven in a clean environment by:

- **CI:** `.github/workflows/install-smoke.yml` (dedicated job; does not bloat
  Redis / skip-fail / auth / browser / Postgres capability lanes).
- **Local command:**

```bash
python scripts/install_smoke.py --list
python scripts/install_smoke.py --profile minimal --python 3.14t
python scripts/install_smoke.py --all --python 3.14t
```

Failures name the **profile ID** and the **resolution path** (the `uv sync` /
pin command for that profile). Import smoke only proves the intended surface is
loadable — it does not replace behavioral integration tests.

Python variants: free-threaded `3.14t` for every profile; GIL `3.14` additionally
for `minimal` and `dev`.

## Supported profile IDs

| Profile | Purpose (short) | Resolution (in-repo) |
| --- | --- | --- |
| `minimal` | Core framework only | `uv sync --no-sources --no-dev` |
| `dev` | Ordinary contributor / default CI | `uv sync --no-sources --group dev` |
| `docs` | Docs site build | `uv sync --no-sources --group docs` |
| `browser` | Playwright deps | `uv sync --no-sources --group dev --group browser` |
| `benchmark` | Framework comparison extra | `uv sync --no-sources --no-dev --extra benchmark` |
| `full` / `all` | Common optional stack aliases | `--extra full` / `--extra all` |
| `extra-forms` … `extra-redis` | Single optional extras | `--no-dev --extra <name>` |
| `chirp-ui-compat` | Chirp UI floor pin (`0.10.0`) | `--group dev --extra ui` then pin |

Machine-readable source of truth: `scripts/dependency_profiles.py`.

## Ordinary contributor setup

Keep day-to-day setup small:

```bash
uv sync --group dev
```

Do **not** run the full profile matrix as part of normal local development.
Use `install-smoke` in CI or the explicit script above when verifying resolution.

## Dependency warning budget (#918)

Dependency migration warnings (`DeprecationWarning`, `PendingDeprecationWarning`,
`FutureWarning`, and Kida's `MigrationWarning`) are an expiring allowlist, not
a global ignore. The file is `scripts/dependency_warning_budget.toml`. Every
allowance names its source, rationale, owner, and expiry. The expiry date is
the first day the allowance fails.

The default pytest run is profile `core` (`dev` is the same lane). A new
dependency warning that is not allowed for that lane fails the run. An expired
allowance fails until it is renewed or removed. Allowances for
`chirp-ui-compat` are compatibility-only: they are omitted from the default
summary and from unrelated capability lanes, and they are enforced when
`CHIRP_CAPABILITY_LANE` is `chirp-ui-compat` or `chirp-ui-compat-shells`.
Warnings raised from Chirp itself stay on pytest's normal reporting path.
The query-interop overlay is not a supported install profile; its allowances
stay on that lane.

```bash
uv run python scripts/dependency_warning_budget.py
```

The same check runs in the CI lint job. Pytest enforces warnings it actually
observes. Do not add a blanket `filterwarnings` ignore or `error` for
`DeprecationWarning`.
