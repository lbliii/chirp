"""Boosted navigation shells must declare queue-and-cancel `hx-sync`.

Without it htmx 4 queues navigations per source element, so two quick clicks on
different links run in parallel and the older, slower response can land last. See
`tests/test_rapid_navigation_browser.py` for the real-browser proof.
"""

import re
from pathlib import Path

import pytest

import chirp.cli.templates.shell as shell_templates
import chirp.cli.templates.v2 as v2_templates

_BOOSTED_OUTLET = re.compile(
    r"<(?P<tag>\w+)\b(?P<attrs>[^>]*\bhx-boost=\"true\"[^>]*\bhx-target=\"(?P<target>#[\w-]+)\"[^>]*)>",
    re.DOTALL,
)


def _template_strings(module) -> dict[str, str]:
    return {
        name: value
        for name, value in vars(module).items()
        if isinstance(value, str) and 'hx-boost="true"' in value
    }


@pytest.mark.parametrize("module", [shell_templates, v2_templates], ids=["shell", "v2"])
def test_scaffold_boosted_shells_replace_in_flight_navigation(module) -> None:
    templates = _template_strings(module)
    assert templates, f"{module.__name__} no longer declares a boosted shell"
    for name, source in templates.items():
        outlets = list(_BOOSTED_OUTLET.finditer(source))
        assert outlets, name
        for outlet in outlets:
            assert f'hx-sync="{outlet.group("target")}:replace"' in outlet.group("attrs"), (
                f"{module.__name__}.{name}: <{outlet.group('tag')}> is boosted into "
                f"{outlet.group('target')} without hx-sync queue-and-cancel"
            )


def test_boost_layout_macro_replaces_in_flight_navigation() -> None:
    layout = (
        Path(__file__).parents[2] / "src/chirp/templating/macros/chirp/layouts/boost.html"
    ).read_text(encoding="utf-8")
    main = re.search(r'<div id="main"[^>]*>', layout, re.DOTALL)
    assert main is not None
    assert 'hx-sync="#main:replace"' in main.group(0)
