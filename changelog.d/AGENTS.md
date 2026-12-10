<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: changelog
Keep towncrier inputs small, valid, security-aware, and written in terms of user-visible impact.
## Protects
- Towncrier fragments compile into the configured release-note structure. `uv run towncrier build --draft` (`changelog-draft`)
## Guardrails
- Public API, scaffold, dependency-floor, and contract changes require fragments.
- Fragments do not begin with a Markdown list dash.
## Owns
- **tests:** `scripts/check_changelog_fragments.py`
- **code:** `changelog.d/`
- **docs:** `CHANGELOG.md`, `docs/release-policy.md`
