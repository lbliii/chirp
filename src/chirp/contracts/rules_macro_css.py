"""Remind applications to style classes emitted by the core macros."""

from __future__ import annotations

import re
from collections.abc import Mapping

from .types import ContractIssue, Severity

# A core-macro import: ``{% from "chirp/alpine.html" import dropdown %}`` (or
# forms.html). Matches the leading ``{%-``/``{%`` plus optional whitespace, the
# from keyword and quoted path.
_CORE_MACRO_IMPORT = re.compile(
    r"""\{%[-\s]+from\s+["']chirp/(?:alpine|forms)\.html["']""",
)

# These classes need application styles.
_DANGLING_CLASSES: tuple[str, ...] = (
    "chirp-dropdown",
    "chirp-dropdown-trigger",
    "chirp-dropdown-panel",
    "chirp-modal",
    "chirp-modal-backdrop",
    "chirp-modal-content",
    "chirp-tabs",
    "chirp-tab",
    "field--error",
    "field-error",
)

# Match each class as a whole class-list token: flanked by a non-class-char (or
# string edge). Class chars are ``[A-Za-z0-9_-]``; forbidding a trailing
# ``[A-Za-z0-9_-]`` keeps ``chirp-dropdown`` from matching an app's own
# ``chirp-dropdown-zone``. Longest alternations are listed first so the engine
# prefers e.g. ``field--error`` over the ``field-error`` prefix overlap.
_DANGLING_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    + "|".join(
        re.escape(class_name)
        for class_name in sorted(
            _DANGLING_CLASSES,
            key=lambda class_name: len(class_name),
            reverse=True,
        )
    )
    + r")(?![A-Za-z0-9_-])",
)


def check_macro_css(
    template_sources: Mapping[str, str],
) -> list[ContractIssue]:
    """Warn once per application template using unstyled core markup."""
    issues: list[ContractIssue] = []
    for template_name in sorted(template_sources):
        if template_name.startswith("chirp/"):
            continue
        source = template_sources[template_name]
        if not (_CORE_MACRO_IMPORT.search(source) or _DANGLING_RE.search(source)):
            continue
        issues.append(
            ContractIssue(
                severity=Severity.WARNING,
                category="macro_css",
                message=(
                    f"Template '{template_name}' uses core chirp macros that emit "
                    "classes such as chirp-dropdown or field--error. "
                    "Check that you "
                    "ship CSS for these classes."
                ),
                template=template_name,
            )
        )
    return issues
