"""Shared Kida analysis for the blocks that actually render in a view."""

from __future__ import annotations

from inspect import signature
from typing import TYPE_CHECKING

from kida import Template

if TYPE_CHECKING:
    from kida import Environment
    from kida.analysis import BlockMetadata

# Older Kida releases merged parent blocks by default. Detect the switch once
# without caching metadata across template reloads or masking analysis errors.
_EXPLICIT_INHERITANCE = "follow_extends" in signature(Template.template_metadata).parameters


def rendered_blocks(template: Template) -> dict[str, BlockMetadata]:
    """Keep child overrides and include blocks supplied by the parent chain."""
    if _EXPLICIT_INHERITANCE and isinstance(template, Template):
        metadata = template.template_metadata(follow_extends=True)
        return metadata.blocks if metadata is not None else {}
    return template.block_metadata()


def discoverable_roots(env: Environment, template_name: str) -> set[str] | None:
    """Use the runtime's block dependencies for both freeze and startup checks."""
    try:
        blocks = rendered_blocks(env.get_template(template_name))
    except Exception:
        # An unavailable template has its own load diagnostic, not a missing key.
        return None
    return {path.split(".", 1)[0] for block in blocks.values() for path in block.depends_on}


class RenderedContext:
    """Kida context-contract input with the effective block dependencies."""

    def __init__(self, template: Template) -> None:
        self.template = template
        self.name = template.name

    def depends_on(self) -> frozenset[str]:
        if _EXPLICIT_INHERITANCE and isinstance(self.template, Template):
            metadata = self.template.template_metadata(follow_extends=True)
            if metadata is not None:
                return metadata.all_dependencies()
        return self.template.depends_on()

    def list_defs(self) -> list[str]:
        return self.template.list_defs()

    def list_blocks(self) -> list[str]:
        return self.template.list_blocks()
