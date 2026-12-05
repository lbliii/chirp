"""Skill contract data shared by authoring and validation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from chirp.skill.manifest import Manifest


@dataclass(frozen=True, slots=True)
class SkillContractRecord:
    """Immutable description of a skill's tool scopes, signing status and finalized identity."""

    name: str
    version: str
    has_signing_key: bool
    tools: tuple[tuple[str, tuple[str, ...]], ...]
    public_key: str = ""
    content_digest: str = ""
    manifest_complete: bool | None = None

    def with_manifest(self, manifest: Manifest | None) -> SkillContractRecord:
        """Include the evidence available when the skill's domain hook finalized its manifest."""
        if manifest is None:
            return self
        return replace(
            self,
            public_key=manifest.public_key,
            content_digest=manifest.content_digest,
            manifest_complete=bool(
                manifest.tools
                and manifest.public_key
                and manifest.content_digest.startswith("sha256:")
            ),
        )
