"""Read-only skill manifest evidence published during App compilation."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.contracts.types import ContractIssue
    from chirp.skill import Manifest


@dataclass(frozen=True, slots=True)
class SkillManifestEntry:
    """A registered skill's finalized manifest or its publication failure."""

    name: str
    manifest: Manifest | None
    publishable: bool
    error: str = ""
    validation_issue: ContractIssue | None = None


def _declared_skill_name(record: Any) -> str | None:
    if isinstance(record, dict):
        return record.get("name")
    return getattr(record, "name", None)


def collect_skill_manifests(
    domains: Iterable[object], declared_skills: object
) -> tuple[SkillManifestEntry, ...]:
    candidates = []
    last_by_name = {}
    for domain in domains:
        if not hasattr(domain, "assemble_manifest"):
            continue
        name = getattr(domain, "name", None)
        if not isinstance(name, str):
            continue
        from chirp.skill import Skill

        publishable = isinstance(domain, Skill)
        if not publishable and not (
            isinstance(declared_skills, Sequence)
            and any(_declared_skill_name(record) == name for record in declared_skills)
        ):
            continue
        last_by_name[name] = len(candidates)
        candidates.append((name, domain, publishable))

    # Receipts include every mounted skill. Contract records resolve to the last
    # matching name, so a shadowed third-party descriptor must never be invoked.
    return tuple(
        _capture_manifest(name, domain, publishable)
        for index, (name, domain, publishable) in enumerate(candidates)
        if publishable or last_by_name[name] == index
    )


def _capture_manifest(name: str, domain: Any, publishable: bool) -> SkillManifestEntry:
    from chirp.skill import Manifest

    try:
        try:
            manifest = domain.manifest
        except RuntimeError as exc:
            return SkillManifestEntry(name, None, publishable, str(exc) if publishable else "")
        if not isinstance(manifest, Manifest):
            # Legacy contract providers need only implement these three fields.
            manifest = Manifest(
                name=name,
                version="",
                tools=tuple(manifest.tools),
                public_key=manifest.public_key,
                provider_keys=(),
                content_digest=manifest.content_digest,
            )
    except Exception as exc:
        from chirp.contracts.checker import plugin_failure_issue

        issue = plugin_failure_issue("SkillContractCheck", exc)
        return SkillManifestEntry(name, None, publishable, type(exc).__name__, issue)
    return SkillManifestEntry(name, manifest, publishable)


def finalized_skill_manifests(app: App) -> tuple[SkillManifestEntry, ...]:
    """Read the published tuple without collecting templates or running checks."""
    app.freeze()
    return app._runtime_state.skill_manifests
