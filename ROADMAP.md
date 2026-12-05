# Chirp roadmap

Start with the [maintainer roadmap](plan/roadmap.md) for the recommended order
of work and the [plan inventory](plan/inventory.md) to check whether an older
proposal shipped, was superseded, or still needs proof. GitHub owns the
execution state, including native dependencies, parent issues, and PR claims.
[Issues](https://github.com/lbliii/chirp/issues) · [Pull requests](https://github.com/lbliii/chirp/pulls)

## Choosing work

From a synced development checkout, query the live backlog with the project
interpreter. The first command ranks eligible maintainer leaves. The second
explains a specific issue's selection, blockers, and required proof.

```sh
uv run python scripts/backlog.py next --limit 5
uv run python scripts/backlog.py explain 918
```

## Cutting a release

Use the current package metadata and the release policy's gate commands for
lint, formatting, types, framework and example tests, benchmarks, changelog
preview, and package build. Compile the changelog at release time.
[Package metadata](pyproject.toml) · [Release gates](docs/release-policy.md#release-gates) · [Changelog](CHANGELOG.md)

## Product boundaries

Keep HTML-first typed returns and named blocks at the public boundary.
New return types, product-data JSON surfaces, and contract severity promotions
need a separate maintainer decision. UI integrations stay optional. Downstream
applications own their schemas, workflows, and moderation.
