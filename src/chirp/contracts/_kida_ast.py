"""Access to the compiled tree for contract checks that need syntax-level facts."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kida import Template
    from kida.nodes import Template as TemplateTree


def compiled_template_tree(template: Template) -> TemplateTree | None:
    """Return the tree retained by Kida, including on bytecode cache hits.

    Kida 0.12's public metadata omits call sites, lexical bindings and block
    ancestry. Use the compiler's tree so checks respect the environment's
    syntax and optimizations. With preserve_ast=False it is unavailable.
    Replace this compatibility read when the supported floor has a public API.
    """
    return getattr(template, "_optimized_ast", None)
