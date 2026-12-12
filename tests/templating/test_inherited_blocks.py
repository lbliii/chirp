"""Blocks inherited from a parent layout count as existing blocks.

Newer Kida lists only a template's own blocks in template_metadata(); Chirp
asks for inherited blocks explicitly so checks behave the same on every
supported Kida version.
"""

from kida import DictLoader, Environment

from chirp.app.hypermedia_program_compiler import _compile_templates
from chirp.http.request import Request
from chirp.templating.composition import PageComposition
from chirp.templating.kida_adapter import KidaAdapter
from chirp.templating.render_plan import build_render_plan, execute_render_plan

TEMPLATES = {
    "base.html": (
        "<main>{% block content %}"
        "<section>{% block sidebar %}side{% endblock %}</section>"
        "{% endblock %}</main>"
    ),
    "page.html": '{% extends "base.html" %}{% block title %}T{% endblock %}',
}


def _env() -> Environment:
    return Environment(loader=DictLoader(TEMPLATES))


def _htmx_fragment_request() -> Request:
    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "headers": [(b"hx-request", b"true"), (b"hx-target", b"sidebar")],
    }
    return Request.from_asgi(scope, receive)


def test_adapter_lists_inherited_blocks() -> None:
    blocks = KidaAdapter(_env()).list_blocks("page.html")
    assert blocks is not None
    assert {"content", "sidebar", "title"} <= set(blocks)


def test_validate_blocks_accepts_block_from_parent_layout() -> None:
    adapter = KidaAdapter(_env())
    comp = PageComposition(template="page.html", fragment_block="sidebar", context={})
    plan = build_render_plan(comp, request=_htmx_fragment_request())
    rendered = execute_render_plan(plan, adapter=adapter, validate_blocks=True)
    assert "side" in rendered.main_html


def test_program_compiler_includes_inherited_blocks() -> None:
    templates, blocks, _enh, _edges = _compile_templates(
        ("page.html",), _env(), {"page.html"}, {"page.html"}
    )
    (page,) = templates
    assert page.load_error is None
    names = {block.name for block in blocks}
    assert {"content", "sidebar", "title"} <= names
