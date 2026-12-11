"""Desktop profile: literal external script URLs an author wrote.

Managed htmx and Alpine tags are Chirp's. This rule flags a ``<script src>``
that still points at another host. Same-origin paths and template expressions
are left alone. It runs only for ``chirp check --profile desktop``.
"""

from __future__ import annotations

import re

from .types import ContractIssue, Severity

_SCRIPT_SRC = re.compile(
    r"""<script\b[^>]*\bsrc\s*=\s*(?P<q>['"])(?P<src>.*?)(?P=q)""",
    re.IGNORECASE | re.DOTALL,
)


def check_external_asset_urls(template_sources: dict[str, str]) -> list[ContractIssue]:
    """Flag ``http``, ``https``, and protocol-relative script URLs in templates."""
    issues: list[ContractIssue] = []
    for template_name, source in template_sources.items():
        seen: set[str] = set()
        for match in _SCRIPT_SRC.finditer(source):
            src = match.group("src").strip()
            if not src or "{{" in src or "{%" in src:
                continue
            lowered = src.lower()
            external = lowered.startswith(("http://", "https://", "//"))
            if not external or src in seen:
                continue
            seen.add(src)
            issues.append(
                ContractIssue(
                    severity=Severity.ERROR,
                    category="external_asset_url",
                    message=(
                        f"Script src {src!r} in {template_name!r} loads from another host. "
                        "A desktop window has no CDN. Use a same-origin path, or "
                        "AppConfig(managed_assets='bundle') so Chirp serves the pinned files."
                    ),
                    template=template_name,
                )
            )
    return issues
