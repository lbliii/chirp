"""Materialize the DevTools browser script on first use."""

from importlib.resources import files


def _load_devtools_js() -> str:
    js_dir = files("chirp.server.devtools") / "js"
    parts = [
        "(function() {",
        "if (window.__chirpHtmxDebugBooted) return;",
        "window.__chirpHtmxDebugBooted = true;",
        "",
    ]
    load_order = ("state", "helpers", "highlight", "collectors", "ui", "inspector", "errors")
    parts.extend((js_dir / f"{name}.js").read_text(encoding="utf-8") for name in load_order)
    parts.append("})();")
    return "\n".join(parts)


BOOT_SCRIPT = _load_devtools_js()
