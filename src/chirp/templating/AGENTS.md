<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: templating
Protect one named-block template surface for pages, fragments, OOB, Suspense, streaming HTML, and SSE payloads.
## Protects
- Render plans, OOB blocks, Suspense, navigation swaps, and fragments fail loud instead of producing visible empty swaps. `uv run pytest tests/templating tests/test_render_plan_fail_loud.py tests/test_suspense.py tests/test_scoped_oob.py tests/contracts/test_oob_pipeline_e2e.py tests/contracts/test_shell_outlet_boosted_navigation.py -q` (`templating-suite`)
- A missing required named block raises BlockNotFoundError. src/chirp/errors.py · `class BlockNotFoundError`
## Guardrails
- Missing visible blocks fail with BlockNotFoundError rather than empty swaps.
- Layouts compose; page templates do not override sibling layout blocks.
- Stream, Suspense, and EventStream remain distinct contracts.
- Do not create a partials system, return empty swaps, or use inheritance to override sibling layout blocks.
## Owns
- **tests:** `tests/templating/`, `tests/test_suspense.py`, `tests/contracts/test_oob_pipeline_e2e.py`, `tests/contracts/test_shell_outlet_boosted_navigation.py`
- **code:** `src/chirp/templating/`
- **docs:** `docs/hypermedia-footguns.md`, `site/content/docs/build-apps/html-fragments/`
