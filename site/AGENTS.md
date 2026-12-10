<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: site
Keep Bengal source content, navigation, search, assets, and release pages aligned without treating generated output as canonical source.
## Protects
- Bengal source links remain valid and generated output stays outside canonical prose. `uv run pytest tests/docs/test_site_link_drift.py -q` (`site-drift`)
## Guardrails
- site/content and config are source; site/public and site/.bengal are generated.
- Release pages agree with CHANGELOG and release policy.
## Owns
- **tests:** `tests/docs/test_site_link_drift.py`
- **code:** `site/content/`, `site/config/`, `site/assets/`
- **docs:** `site/content/`
