<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->
# Steward: plan
Keep roadmap and backlog artifacts honest about status, native GitHub hierarchy, blockers, decisions, proof, and not-now scope.
## Protects
- Active work and hierarchy remain authoritative in GitHub issues rather than duplicated roadmap checklists. plan/roadmap.md · `GitHub`
- Every open unblocked parent reaches a ready leaf through live GitHub parent/sub-issue relationships.
## Guardrails
- GitHub issues own active work and parent/sub-issue relationships.
- Ready is leaf-only; good-first issues remain contributor work.
- Plans never masquerade as shipped documentation.
- Do not duplicate issue scope in roadmap files or mark parents ready.
## Owns
- **tests:** `scripts/backlog.py`
- **code:** `plan/`
- **docs:** `plan/`, `docs/rfcs/`
