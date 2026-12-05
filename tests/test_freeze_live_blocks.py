"""Tests for ``chirp freeze`` live-block placeholder rewriting."""

from pathlib import Path

import pytest

from chirp import App, AppConfig
from chirp.freeze import freeze
from chirp.templating.returns import Fragment, Template


@pytest.fixture
def tmpl_dir(tmp_path: Path) -> Path:
    d = tmp_path / "templates"
    d.mkdir()
    (d / "page.html").write_text(
        "<!doctype html><html><body>\n"
        "<h1>{{ title }}</h1>\n"
        "{% block static_hero %}<section>STATIC-HERO for {{ title }}</section>{% end %}\n"
        "{% block recent_updates %}"
        "<ul class='updates'>"
        "<li>u1 for {{ title }}</li>"
        "<li>u2 for {{ title }}</li>"
        "</ul>"
        "{% end %}\n"
        "</body></html>\n"
    )
    return d


async def test_live_block_rewritten_to_placeholder(tmpl_dir: Path, tmp_path: Path) -> None:
    app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

    @app.route("/hello")
    def show():
        return Template("page.html", title="World")

    @app.live_block("/hello", "recent_updates")
    def live():
        return Fragment("page.html", "recent_updates", title="World")

    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert result.errors == []

    html = (output / "hello" / "index.html").read_text()

    assert "<ul class='updates'>" not in html
    assert "u1 for World" not in html

    assert 'hx-get="/_frag/hello?_b=recent_updates"' in html
    assert 'hx-trigger="load"' in html
    assert 'hx-swap="innerHTML"' in html
    assert 'data-chirp-live="recent_updates"' in html

    assert "STATIC-HERO for World" in html


async def test_no_live_blocks_produces_identical_output(tmpl_dir: Path, tmp_path: Path) -> None:
    """Invariant 1 — pure-static freeze is byte-identical with/without the feature."""

    def build_app() -> App:
        app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

        @app.route("/hello")
        def show():
            return Template("page.html", title="World")

        return app

    out_a = tmp_path / "dist_a"
    await freeze(build_app(), out_a)

    out_b = tmp_path / "dist_b"
    await freeze(build_app(), out_b)

    html_a = (out_a / "hello" / "index.html").read_bytes()
    html_b = (out_b / "hello" / "index.html").read_bytes()
    assert html_a == html_b

    assert b"/_frag/" not in html_a
    assert b"data-chirp-live" not in html_a


async def test_skeleton_rendered_in_placeholder(tmpl_dir: Path, tmp_path: Path) -> None:
    app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

    @app.route("/hello")
    def show():
        return Template("page.html", title="World")

    @app.live_block(
        "/hello",
        "recent_updates",
        skeleton="<div class='skel'>Loading…</div>",
        trigger="load delay:100ms",
    )
    def live():
        return Fragment("page.html", "recent_updates", title="World")

    output = tmp_path / "dist"
    await freeze(app, output)
    html = (output / "hello" / "index.html").read_text()

    assert "<div class='skel'>Loading…</div>" in html
    assert 'hx-trigger="load delay:100ms"' in html


async def test_non_live_block_untouched(tmpl_dir: Path, tmp_path: Path) -> None:
    """Only the declared block gets rewritten; siblings stay static."""
    app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

    @app.route("/hello")
    def show():
        return Template("page.html", title="World")

    @app.live_block("/hello", "recent_updates")
    def live():
        return Fragment("page.html", "recent_updates", title="World")

    output = tmp_path / "dist"
    await freeze(app, output)
    html = (output / "hello" / "index.html").read_text()

    assert "<section>STATIC-HERO for World</section>" in html
    assert 'data-chirp-live="static_hero"' not in html


async def test_origin_500_leaves_skeleton_visible(tmpl_dir: Path, tmp_path: Path) -> None:
    """When the origin returns 500 the placeholder stays intact in frozen HTML.

    The graceful-degradation guarantee: frozen pages must be viewable even if
    the origin is unreachable. htmx will fail the swap silently and leave the
    skeleton content on the page.
    """
    app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

    @app.route("/hello")
    def show():
        return Template("page.html", title="World")

    @app.live_block(
        "/hello",
        "recent_updates",
        skeleton="<div class='fallback'>No updates available.</div>",
    )
    def live():
        raise RuntimeError("origin unavailable")

    output = tmp_path / "dist"
    await freeze(app, output)
    html = (output / "hello" / "index.html").read_text()

    assert "<div class='fallback'>No updates available.</div>" in html
    assert 'hx-get="/_frag/hello?_b=recent_updates"' in html


async def test_parametric_route_placeholder_uses_concrete_url(
    tmpl_dir: Path, tmp_path: Path
) -> None:
    app = App(config=AppConfig(template_dir=str(tmpl_dir), debug=False))

    @app.route("/docs/{slug}")
    def show(slug: str):
        return Template("page.html", title=slug)

    @app.freeze_params("/docs/{slug}")
    def params():
        return [{"slug": "intro"}, {"slug": "advanced"}]

    @app.live_block("/docs/{slug}", "recent_updates")
    def live(slug: str):
        return Fragment("page.html", "recent_updates", title=slug)

    output = tmp_path / "dist"
    await freeze(app, output)

    intro_html = (output / "docs" / "intro" / "index.html").read_text()
    assert 'hx-get="/_frag/docs/intro?_b=recent_updates"' in intro_html
    assert "u1 for intro" not in intro_html

    adv_html = (output / "docs" / "advanced" / "index.html").read_text()
    assert 'hx-get="/_frag/docs/advanced?_b=recent_updates"' in adv_html
    assert "u1 for advanced" not in adv_html


@pytest.mark.parametrize("static_first", [True, False])
@pytest.mark.parametrize("mode", ["template", "inherited", "composed"])
async def test_live_block_is_selected_by_name_among_identical_siblings(
    tmp_path, static_first, mode
):
    from xml.etree import ElementTree

    from chirp.pages.types import LayoutChain, LayoutInfo
    from chirp.templating.composition import PageComposition
    from chirp.testing import TestClient

    fixed = '<section id="fixed">{% block fixed %}<b>Same</b>{% end %}</section>'
    live = '<section id="live">{% block updates %}<b>Same</b>{% end %}</section>'
    sections = fixed + live if static_first else live + fixed
    leaf = "{% block page_root %}<main>" + sections + "</main>{% end %}"
    if mode == "inherited":
        (tmp_path / "base.html").write_text(leaf)
        leaf = '{% extends "base.html" %}'
    (tmp_path / "page.html").write_text(leaf)
    (tmp_path / "layout.html").write_text("<html><body>{% block content %}{% end %}</body></html>")
    app = App(AppConfig(template_dir=tmp_path))

    @app.route("/")
    def home():
        if mode == "composed":
            return PageComposition(
                "page.html",
                page_block="page_root",
                layout_chain=LayoutChain((LayoutInfo("layout.html", "body", 0),)),
            )
        return Template("page.html")

    @app.live_block("/", "updates")
    def updates():
        pytest.fail("Freeze must use the route's actual render")

    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert result.errors == []
    html = (output / "index.html").read_text()
    main = ElementTree.fromstring(  # noqa: S314 — input is the local template fixture above.
        "<main>" + html.split("<main>")[1].split("</main>")[0] + "</main>"
    )
    assert main.find("./section[@id='live']/div[@data-chirp-live='updates']") is not None
    assert main.findtext("./section[@id='fixed']/b") == "Same"
    async with TestClient(app) as client:
        response = await client.get("/")
        assert "data-chirp-live" not in response.text
        assert response.text.count("<b>Same</b>") == 2


async def test_search_and_cross_references_use_original_live_content(tmp_path):
    import json

    (tmp_path / "page.html").write_text(
        "<html><head><title>News</title></head><body><article>"
        '{% block updates %}<a href="/other">Night edition</a>{% end %}'
        "</article></body></html>"
    )
    app = App(AppConfig(template_dir=tmp_path))
    app.route("/")(lambda: Template("page.html"))
    app.route("/other")(lambda: "<p>More</p>")
    app.live_block("/", "updates")(lambda: None)
    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert result.errors == []
    page = (output / "index.html").read_text()
    assert "Night edition" not in page
    assert 'data-chirp-live="updates"' in page
    assert 'data-chirp="sse-lifecycle"' in page
    assert "Night edition" in (output / "_search-index.js").read_text()
    assert json.loads((output / "_xref.json").read_text())["pages"]["/"]["references"] == ["/other"]


@pytest.mark.parametrize(
    ("source", "blocks", "reason"),
    [
        ("{% if show %}{% block x %}same{% end %}{% end %}<b>same</b>", ("x",), "occur once"),
        ("{% for n in items %}{% block x %}same{% end %}{% end %}", ("x",), "occur once"),
        ("{% block x %}A{% block y %}B{% end %}{% end %}", ("x", "y"), "occur once"),
        ("{% block x %}{% end %}{% block y %}Y{% end %}", ("x", "y"), "rendered empty"),
        ("{% block x %}same{% end %}", ("x", "absent"), "unknown block"),
    ],
)
async def test_unverifiable_live_block_keeps_original_page(tmp_path, source, blocks, reason):
    from chirp.testing import TestClient

    (tmp_path / "page.html").write_text("<main>" + source + "</main>")
    app = App(AppConfig(template_dir=tmp_path))
    app.route("/")(lambda: Template("page.html", show=False, items=[1, 2]))
    for block in blocks:
        app.live_block("/", block)(lambda: None)
    async with TestClient(app) as client:
        expected = (await client.get("/")).text
    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert len(result.errors) == 1
    assert reason in result.errors[0]
    assert (output / "index.html").read_text() == expected


async def test_middleware_changed_live_text_never_rewrites_a_matching_static_sibling(tmp_path):
    from dataclasses import replace

    from chirp.testing import TestClient

    (tmp_path / "page.html").write_text(
        "<main><aside>Same</aside><section>{% block updates %}Same{% end %}</section></main>"
    )
    app = App(AppConfig(template_dir=tmp_path))

    async def edit_response(request, next):
        response = await next(request)
        return replace(response, body=response.text.replace("<section>Same", "<section>Changed"))

    app.add_middleware(edit_response)
    app.route("/")(lambda: Template("page.html"))
    app.live_block("/", "updates")(lambda: None)
    async with TestClient(app) as client:
        expected = (await client.get("/")).text
    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert len(result.errors) == 1
    assert "middleware" in result.errors[0]
    assert (output / "index.html").read_text() == expected


@pytest.mark.parametrize(
    ("template", "original", "changed"),
    [
        ("Xa{% block live %}bc{% end %}Y", "XabcY", "XabbcY"),
        ("{% block live %}ab{% end %}c", "abc", "aabc"),
        ("X{% block live %}ab{% end %}cY", "XabcY", "XabbcY"),
    ],
)
async def test_middleware_insertion_overlapping_a_live_boundary_is_ambiguous(
    tmp_path, template, original, changed
):
    from dataclasses import replace

    (tmp_path / "page.html").write_text(template)
    app = App(AppConfig(template_dir=tmp_path))
    app.route("/")(lambda: Template("page.html"))
    app.live_block("/", "live")(lambda: None)

    async def insert(request, next):
        response = await next(request)
        return replace(response, body=response.text.replace(original, changed))

    app.add_middleware(insert)
    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert len(result.errors) == 1
    assert "middleware insertion overlaps live block 'live'" in result.errors[0]
    assert (output / "index.html").read_text() == changed


async def test_multiple_named_live_blocks_with_identical_static_sibling(tmp_path):
    (tmp_path / "page.html").write_text(
        "<i>{% block x %}same{% end %}</i><b>same</b><u>{% block y %}same{% end %}</u>"
    )
    app = App(AppConfig(template_dir=tmp_path))
    app.route("/")(lambda: Template("page.html"))
    for block in ("y", "x"):
        app.live_block("/", block)(lambda: None)
    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert result.errors == []
    html = (output / "index.html").read_text()
    assert html.startswith('<i><div hx-get="/_frag/?_b=x"')
    assert '</div></i><b>same</b><u><div hx-get="/_frag/?_b=y"' in html


async def test_freeze_tracks_known_html_injections_across_custom_middleware(tmp_path):
    from dataclasses import replace

    from chirp.middleware.inject import HTMLInject
    from chirp.testing import TestClient

    (tmp_path / "page.html").write_text(
        "<body><aside>Same</aside><section>{% block live %}Same{% end %}</section></body>"
    )
    app = App(AppConfig(template_dir=tmp_path))

    async def wrap(request, next):
        response = await next(request)
        return replace(response, body="<!--begin-->" + response.text + "<!--end-->")

    async def append_note(request, next):
        response = await next(request)
        return replace(response, body=response.text + "<!--note-->")

    app.add_middleware(wrap)
    app.add_middleware(HTMLInject("<i>Note</i>", before="<section>"))
    app.add_middleware(append_note)
    app.route("/")(lambda: Template("page.html"))
    app.live_block("/", "live")(lambda: None)
    async with TestClient(app) as client:
        original = (await client.get("/")).text
    assert original.startswith("<!--begin--><body><aside>Same</aside><i>Note</i>")
    assert original.endswith("<!--note--><!--end-->")
    assert 'data-chirp="sse-lifecycle"' in original
    output = tmp_path / "dist"
    result = await freeze(app, output)
    assert result.errors == []
    frozen = (output / "index.html").read_text()
    assert frozen.split("<section>")[0] == original.split("<section>")[0]
    assert frozen.split("</section>")[1] == original.split("</section>")[1]
    assert '<section><div hx-get="/_frag/?_b=live"' in frozen


@pytest.mark.parametrize("show_slot", [False, True])
async def test_layout_content_slot_next_to_a_literal_copy_of_the_leaf(tmp_path, show_slot):
    from chirp.pages.types import LayoutChain, LayoutInfo
    from chirp.templating.composition import PageComposition
    from chirp.testing import TestClient

    (tmp_path / "outer.html").write_text("<main>{% block content %}{% end %}</main>")
    (tmp_path / "inner.html").write_text(
        "<aside>Same</aside>{% if show %}{% block content %}{% end %}{% end %}"
    )
    (tmp_path / "leaf.html").write_text("{% block live %}<aside>Same</aside>{% end %}")
    app = App(AppConfig(template_dir=tmp_path))
    app.route("/")(
        lambda: PageComposition(
            "leaf.html",
            context={"show": show_slot},
            page_block="live",
            layout_chain=LayoutChain(
                (LayoutInfo("outer.html", "outer", 0), LayoutInfo("inner.html", "inner", 1))
            ),
        )
    )
    app.live_block("/", "live")(lambda: None)
    async with TestClient(app) as client:
        original = (await client.get("/")).text
    assert original == "<main>" + "<aside>Same</aside>" * (2 if show_slot else 1) + "</main>"
    output = tmp_path / "dist"
    result = await freeze(app, output)
    html = (output / "index.html").read_text()
    if show_slot:
        assert result.errors == []
        assert html.startswith('<main><aside>Same</aside><div hx-get="/_frag/?_b=live"')
    else:
        assert len(result.errors) == 1
        assert "cannot verify the content slot" in result.errors[0]
        assert html == original


@pytest.mark.parametrize(
    ("template", "prefix", "suffix", "error"),
    [
        ("x{% block live %}y{% end %}", "x", "xy", "duplicated the page"),
        ("{% block live %}a{% end %}a", "ab", "ba", "different live block positions"),
        ("x{% block live %}y{% end %}", "x", "zz", None),
    ],
)
async def test_custom_wrapper_has_one_unambiguous_live_block_position(
    tmp_path, template, prefix, suffix, error
):
    from dataclasses import replace

    from chirp.testing import TestClient

    (tmp_path / "page.html").write_text(template)
    app = App(AppConfig(template_dir=tmp_path))
    app.route("/")(lambda: Template("page.html"))
    app.live_block("/", "live")(lambda: None)

    async def wrap(request, next):
        response = await next(request)
        return replace(response, body=prefix + response.text + suffix)

    app.add_middleware(wrap)
    async with TestClient(app) as client:
        original = (await client.get("/")).text
    output = tmp_path / "dist"
    result = await freeze(app, output)
    html = (output / "index.html").read_text()
    if error:
        assert len(result.errors) == 1
        assert error in result.errors[0]
        assert html == original
    else:
        assert result.errors == []
        assert original == "xxyzz"
        assert html.startswith('xx<div hx-get="/_frag/?_b=live"')
        assert html.endswith("</div>zz")
