"""Chirp DevTools (⌁⌁) — debug overlay for development mode.

The app injects a single script tag on full-page responses. The script itself
is served from an internal route and is idempotent, so it can be included on
multiple navigations without duplicating listeners or toast containers.

The overlay monitors HTMX requests, SSE connections, View Transitions, render
plans, layout chains, route metadata, DOM diffs, and provides an element inspector.

Shortcuts: Ctrl+Shift+D toggles the drawer; Ctrl+Shift+K toggles the inspector.
Set ``localStorage`` key ``chirp-debug-verbose`` to ``1`` to log boot to console.
Browser-capable agents can call ``window.ChirpHtmxDebug.help()`` after loading
a debug page to discover the machine-readable API.

Features (v3):

- **Rosettes syntax highlighting**: Highlighted response previews, curl commands,
  and DOM diffs via ``/__chirp/debug/highlight`` endpoint (GET, base64 code).
- **SSE monitor**: Native Chirp EventStream lifecycle traces and event log.
- **Network waterfall**: Inline bars for request timing phases.
- **View Transition tracking**: Hooks ``document.startViewTransition`` lifecycle.
- **DOM diff**: Before/after swap snapshots with unified diff view.
- **Render plan inspector**: Decodes ``X-Chirp-Render-Plan`` header into detail panel.
- **Compiled transition evidence**: Correlates bounded return traces with
  public-safe compiler edge descriptions and reports explicitly expected mode gaps.

The JavaScript modules under ``devtools/js/`` are assembled when the boot
script is requested.
"""

import html
import json
from collections.abc import Mapping

__all__ = [
    "DEVTOOLS_BOOT_JS",
    "DEVTOOLS_BOOT_PATH",
    "DEVTOOLS_BOOT_SNIPPET",
    "HIGHLIGHT_PATH",
    "HTMX_DEBUG_BOOT_JS",
    "HTMX_DEBUG_BOOT_PATH",
    "HTMX_DEBUG_BOOT_SNIPPET",
    "handle_highlight_request",
    "highlight_code",
]

DEVTOOLS_BOOT_PATH = "/__chirp/debug/htmx.js"
HIGHLIGHT_PATH = "/__chirp/debug/highlight"

DEVTOOLS_BOOT_SNIPPET = (
    f'<script src="{DEVTOOLS_BOOT_PATH}" data-chirp-debug="htmx" defer></script>'
)

# Backwards-compatible aliases
HTMX_DEBUG_BOOT_PATH = DEVTOOLS_BOOT_PATH
HTMX_DEBUG_BOOT_SNIPPET = DEVTOOLS_BOOT_SNIPPET

_HAS_ROSETTES = False
try:
    from rosettes import highlight as _rosettes_highlight
    from rosettes import supports_language as _rosettes_supports

    _HAS_ROSETTES = True
except ImportError:
    pass


def highlight_code(code: str, language: str) -> str:
    """Highlight code via Rosettes if available, else return HTML-escaped ``<pre>``."""
    if _HAS_ROSETTES and _rosettes_supports(language):
        return _rosettes_highlight(code, language)
    escaped = html.escape(code)
    return f'<pre class="chirp-hl-fallback"><code>{escaped}</code></pre>'


def handle_highlight_request(query_params: Mapping[str, str]) -> str:
    """Handle GET /__chirp/debug/highlight — returns JSON ``{"html": "..."}``."""
    import base64

    raw = query_params.get("code", "")
    try:
        code = base64.b64decode(raw).decode("utf-8")
    except Exception:
        code = raw
    language = query_params.get("lang", "text")
    highlighted = highlight_code(code, language)
    return json.dumps({"html": highlighted})


def _get_boot_script() -> str:
    """Load the immutable script once, under Python's module import lock."""
    from chirp.server.devtools._bundle import BOOT_SCRIPT

    return BOOT_SCRIPT


def __getattr__(name: str) -> str:
    if name in {"DEVTOOLS_BOOT_JS", "HTMX_DEBUG_BOOT_JS"}:
        return _get_boot_script()
    raise AttributeError(
        f"Module {__name__!r} has no attribute {name!r}. Use dir() to list its exports."
    )


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))
