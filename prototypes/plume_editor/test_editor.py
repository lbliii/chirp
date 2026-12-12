"""Span mapping, byte-exact splices, undo and redo, and the render worker's limits."""

import re
import shutil
from pathlib import Path

import pytest

pytest.importorskip(
    "plume", reason="the Plume editor needs plume-pages; see prototypes/plume_editor/README.md"
)
pytest.importorskip(
    "tomlkit", reason="the Plume editor needs tomlkit; see prototypes/plume_editor/README.md"
)

from prototypes.plume_editor import edits
from prototypes.plume_editor.client import RenderStoppedError, RenderWorker
from prototypes.plume_editor.index import MARK, index, mark
from prototypes.plume_editor.patches import History, Splice, apply_splices, digest
from prototypes.plume_editor.workspace import Workspace

SAMPLE = Path(__file__).with_name("sample")
PLUME_FILES = sorted(SAMPLE.rglob("*.plume"))

COMMENTED = """@plume 1
# the page header; this comment must survive
title = "Shop"   # trailing comment
lang = "en"

@data
[items]
type = "list[str]"
value = ["a", "b"]  # inline

@layout
{# a Kida comment #}
<section class="hero">
  <h1 class="big">Hello</h1>
  <p>Text with {{ items | length }} items</p>
  <ul>
  {% for i in items %}
    <li data-x='{{ i }}'>{{ i }}</li>
  {% end %}
  </ul>
  <img src="/a.png" alt="">
</section>
"""


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    shutil.copytree(SAMPLE, tmp_path / "ws")
    return tmp_path / "ws" / "store"


@pytest.fixture(scope="module")
def worker():
    w = RenderWorker(timeout=8)
    yield w
    w.close()


@pytest.mark.parametrize("path", PLUME_FILES, ids=lambda p: str(p.relative_to(SAMPLE)))
def test_every_element_span_starts_at_its_tag_and_round_trips_through_marks(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    idx = index(text)
    for start, node in idx.elements.items():
        assert (
            text.startswith("<" + node.tag, start)
            or text[start + 1 : start + 1 + len(node.tag)].lower() == node.tag
        )
        assert node.start < node.open_end <= node.end
        if node.close_start is not None and node.tag not in (
            "script",
            "style",
            "textarea",
            "title",
        ):
            assert text[node.close_start : node.end].lower().startswith("</" + node.tag)
    marked = mark(text, 3)
    assert marked.count("\n") == text.count("\n")
    found = [int(m) for m in re.findall(MARK + r'="3:(\d+)"', marked)]
    assert sorted(found) == sorted(s for s, n in idx.elements.items() if not n.dynamic_tag)
    assert re.sub(r' data-plume-at="\d+:\d+"', "", marked) == text


def test_rendered_marks_all_resolve_to_indexed_elements(tree: Path, worker: RenderWorker) -> None:
    ws = Workspace(tree, worker=worker)
    names = ws.plume_files()
    for route in ("/", "/cart", "/products/prism-lamp"):
        reply = ws.render(route)
        assert reply["ok"], reply
        marks = re.findall(MARK + r'="(\d+):(\d+)"', reply["html"])
        assert marks
        for fid, at in marks:
            assert int(at) in ws.index(names[int(fid)]).elements


def test_render_matches_plume_build_without_marks(tree: Path, worker: RenderWorker) -> None:
    from plume.routes import RouteTree

    ws = Workspace(tree, worker=worker)
    html = ws.render("/")["html"]
    assert re.sub(r' data-plume-at="\d+:\d+"', "", html) == RouteTree.load(tree).render("/")


def _check_outside(before: str, after: str, start: int, end: int, new: str) -> None:
    assert after[:start] == before[:start]
    assert after[start + len(new) :] == before[end:]


def test_attr_and_text_splices_keep_every_other_byte() -> None:
    idx = index(COMMENTED)
    h1 = next(n for n in idx.elements.values() if n.tag == "h1")
    for sp in (
        edits.set_attr("p", idx, h1.start, "class", "huge"),
        edits.set_attr("p", idx, h1.start, "id", "top"),
        edits.set_attr("p", idx, h1.start, "class", None),
        edits.set_text("p", idx, h1.start, "Hi there"),
    ):
        (s,) = sp
        out, _ = apply_splices(COMMENTED, sp)
        _check_outside(COMMENTED, out, s.start, s.end, s.text)
        assert "# the page header; this comment must survive" in out
        assert "{# a Kida comment #}" in out


def test_setting_edit_keeps_toml_comments_and_spacing() -> None:
    idx = index(COMMENTED)
    out, _ = apply_splices(COMMENTED, edits.set_setting("p", idx, "title", "Shop · Winter"))
    assert out == COMMENTED.replace(
        'title = "Shop"   # trailing', 'title = "Shop · Winter"   # trailing'
    )


def test_delete_duplicate_and_move_produce_hand_written_text() -> None:
    idx = index(COMMENTED)
    h1 = next(n for n in idx.elements.values() if n.tag == "h1")
    p = next(n for n in idx.elements.values() if n.tag == "p")
    out, _ = apply_splices(COMMENTED, edits.delete("p", idx, h1.start))
    assert out == COMMENTED.replace('  <h1 class="big">Hello</h1>\n', "")
    out, _ = apply_splices(COMMENTED, edits.duplicate("p", idx, h1.start))
    assert out == COMMENTED.replace(
        '  <h1 class="big">Hello</h1>\n',
        '  <h1 class="big">Hello</h1>\n  <h1 class="big">Hello</h1>\n',
    )
    out, _ = apply_splices(COMMENTED, edits.move("p", idx, p.start, h1.start, "before"))
    assert out.index("<p>") < out.index("<h1")
    assert out.count("<p>") == 1
    assert len(out) == len(COMMENTED)
    section = next(n for n in idx.elements.values() if n.tag == "section")
    ul = next(n for n in idx.elements.values() if n.tag == "ul")
    out, _ = apply_splices(COMMENTED, edits.move("p", idx, ul.start, h1.start, "before"))
    block = "  <ul>\n  {% for i in items %}\n    <li data-x='{{ i }}'>{{ i }}</li>\n  {% end %}\n  </ul>\n"
    assert out == COMMENTED.replace(block, "").replace(
        '  <h1 class="big">', block + '  <h1 class="big">'
    )
    assert section.start < ul.start


def test_no_op_open_and_save_is_identical(tree: Path) -> None:
    hist = History(tree)
    before = {p: p.read_bytes() for p in tree.rglob("*.plume")}
    for p in before:
        rel = p.relative_to(tree).as_posix()
        hist.apply("noop", [Splice(rel, 0, 0, "")], {rel: digest(p.read_text(encoding="utf-8"))})
    assert {p: p.read_bytes() for p in before} == before


def test_undo_redo_restores_exact_bytes_across_files(tree: Path, worker: RenderWorker) -> None:
    ws = Workspace(tree, worker=worker)
    original = {rel: ws.text(rel) for rel in ws.plume_files()}
    page = "page.plume"
    layout = "_layout.plume"
    snapshots = []
    for rel in (page, layout, page):
        idx = ws.index(rel)
        first = min(idx.elements)
        ws.edit(
            {
                "op": "attr",
                "file": rel,
                "at": first,
                "name": "data-test",
                "value": "x" * len(snapshots),
            }
        )
        snapshots.append({r: ws.text(r) for r in original})
    ws.edit({"op": "setting", "file": page, "key": "title", "value": "Changed"})
    for _ in range(4):
        assert ws.undo()
    assert {r: ws.text(r) for r in original} == original
    assert not ws.undo()
    for snap in snapshots:
        assert ws.redo()
        assert {r: ws.text(r) for r in original} == snap


def test_outside_change_drops_stale_history_and_never_loses_text(
    tree: Path, worker: RenderWorker
) -> None:
    ws = Workspace(tree, worker=worker)
    idx = ws.index("page.plume")
    ws.edit(
        {"op": "attr", "file": "page.plume", "at": min(idx.elements), "name": "id", "value": "x"}
    )
    outside = ws.text("page.plume").replace("Winter light", "Agent wrote this")
    (tree / "page.plume").write_text(outside, encoding="utf-8")
    assert not ws.undo()
    assert ws.text("page.plume") == outside


def test_insert_component_from_library(tree: Path, worker: RenderWorker) -> None:
    ws = Workspace(tree, worker=worker)
    assert {c.name for c in ws.components()} >= {"note"}
    idx = ws.index("page.plume")
    section = next(n for n in idx.elements.values() if n.tag == "section")
    ws.edit(
        {
            "op": "insert",
            "file": "page.plume",
            "at": section.start,
            "where": "inside",
            "component": "note",
        }
    )
    assert "plume-note" in ws.text("page.plume")
    assert not [i for i in ws.render("/")["issues"] if i["severity"] == "error"]


def test_worker_stops_a_runaway_render_and_recovers() -> None:
    w = RenderWorker(timeout=1.5)
    try:
        # Keep the worker busy even on fast machines without accumulating output.
        spin = '@plume 1\ntitle = "x"\n\n@layout\n{% for a in range(9000) %}{% for b in range(9000) %}{% for c in range(9000) %}{% if c == -1 %}x{% end %}{% end %}{% end %}{% end %}\n'
        with pytest.raises(RenderStoppedError, match="stopped after"):
            w.request({"kind": "fragment", "text": spin})
        ok = w.request(
            {"kind": "fragment", "text": '@plume 1\ntitle = "x"\n\n@layout\n<p>fine</p>\n'}
        )
        assert ok["ok"]
        assert ok["html"].strip() == "<p>fine</p>"
        assert w.restarts == 1
    finally:
        w.close()


def test_worker_has_no_network_and_no_inherited_environment(worker: RenderWorker) -> None:
    probe = worker.request({"kind": "probe"})
    assert probe["network"] == "blocked"
    assert set(probe["env"]) <= {"PATH", "LANG", "__CF_USER_TEXT_ENCODING", "LC_CTYPE"}


def test_worker_memory_cap_ends_the_process() -> None:
    w = RenderWorker(timeout=20, memory_mb=200)
    try:
        hog = '@plume 1\ntitle = "x"\n\n@layout\n{% for a in range(5000) %}{% for b in range(5000) %}{% for c in range(5000) %}x{% end %}{% end %}{% end %}\n'
        with pytest.raises(RenderStoppedError, match="memory cap or crash"):
            w.request({"kind": "fragment", "text": hog})
    finally:
        w.close()
