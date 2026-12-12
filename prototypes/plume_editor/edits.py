"""Edits as splices. Each function reads the file's index and returns the splices.

Nothing here reprints a file. Layout edits replace one span; settings edits run
tomlkit on just the @plume section text, which keeps its comments and spacing.
"""

import html
import textwrap

import tomlkit

from .index import FileIndex, Node
from .patches import Splice


class EditError(ValueError):
    """The edit cannot be made at this element."""


def element(idx: FileIndex, at: int) -> Node:
    node = idx.elements.get(at)
    if node is None:
        raise EditError("no element starts there; the file may have changed")
    return node


def _line_start(text: str, pos: int) -> int:
    return text.rfind("\n", 0, pos) + 1


def _indent(text: str, node: Node) -> str:
    ls = _line_start(text, node.start)
    before = text[ls : node.start]
    return before if before.strip() == "" else ""


def _own_lines(text: str, node: Node) -> tuple[int, int] | None:
    """The node's span widened to whole lines, when nothing else shares them."""
    ls = _line_start(text, node.start)
    nl = text.find("\n", node.end)
    le = len(text) if nl < 0 else nl + 1
    if text[ls : node.start].strip() or text[node.end : le].strip():
        return None
    return ls, le


def _reindent_any(snippet: str, indent: str, source_indent: str | None = None) -> str:
    """Lines after the first take indent. source_indent is the indent the snippet had in its file."""
    if source_indent is None:
        lines = textwrap.dedent(snippet.strip("\n")).split("\n")
    else:
        lines = snippet.split("\n")
        lines = [lines[0], *[ln.removeprefix(source_indent) for ln in lines[1:]]]
    return "\n".join([lines[0], *[(indent + ln) if ln.strip() else ln for ln in lines[1:]]])


def set_attr(rel: str, idx: FileIndex, at: int, name: str, value: str | None) -> list[Splice]:
    node = element(idx, at)
    if node.dynamic_tag:
        raise EditError("this tag is built with Kida; edit it in the source")
    attr = node.attr(name.lower())
    if attr is not None and attr.dynamic:
        raise EditError("this value holds Kida; edit it in the source")
    if value is None:
        if attr is None:
            return []
        start = attr.start
        while start > node.start and idx.text[start - 1] in " \t":
            start -= 1
        return [Splice(rel, start, attr.end, "")]
    quoted = value.replace("&", "&amp;").replace('"', "&quot;")
    if attr is None:
        pos = node.open_end - (2 if idx.text[node.open_end - 2 : node.open_end] == "/>" else 1)
        return [Splice(rel, pos, pos, f' {name}="{quoted}"')]
    if attr.value_start is None:
        return [Splice(rel, attr.end, attr.end, f'="{quoted}"')]
    q = idx.text[attr.value_start - 1]
    if q in "\"'":
        if q == "'":
            quoted = value.replace("&", "&amp;").replace("'", "&#39;")
        return [Splice(rel, attr.value_start, attr.value_end, quoted)]  # type: ignore[arg-type]
    return [Splice(rel, attr.value_start, attr.value_end, f'"{quoted}"')]  # type: ignore[arg-type]


def inner_source(idx: FileIndex, node: Node) -> str | None:
    if node.close_start is None or node.children:
        return None
    return idx.text[node.open_end : node.close_start]


def set_text(rel: str, idx: FileIndex, at: int, value: str) -> list[Splice]:
    """Replace the text inside an element that holds no tags. Kida in the text stays Kida."""
    node = element(idx, at)
    if inner_source(idx, node) is None:
        raise EditError("only elements that hold plain text have editable text")
    if "<" in value and "{" not in value:
        value = html.escape(value, quote=False)
    return [Splice(rel, node.open_end, node.close_start, value)]  # type: ignore[arg-type]


def delete(rel: str, idx: FileIndex, at: int) -> list[Splice]:
    node = element(idx, at)
    span = _own_lines(idx.text, node) or (node.start, node.end)
    return [Splice(rel, *span, "")]


def _insertion(
    rel: str,
    idx: FileIndex,
    target: Node,
    where: str,
    snippet: str,
    source_indent: str | None = None,
) -> Splice:
    text = idx.text
    indent = _indent(text, target)

    def _reindent(s: str, ind: str) -> str:
        return _reindent_any(s, ind, source_indent)

    if where == "before":
        if indent or _line_start(text, target.start) == target.start:
            ls = _line_start(text, target.start)
            return Splice(rel, ls, ls, indent + _reindent(snippet, indent) + "\n")
        return Splice(rel, target.start, target.start, _reindent(snippet, ""))
    if where == "after":
        return Splice(
            rel,
            target.end,
            target.end,
            "\n" + indent + _reindent(snippet, indent) if indent else _reindent(snippet, ""),
        )
    if where == "inside":
        if target.close_start is None or target.kind != "element":
            raise EditError("nothing can go inside this element")
        child = indent + "  "
        ls = _line_start(text, target.close_start)
        if ls > target.open_end and not text[ls : target.close_start].strip():
            return Splice(rel, ls, ls, child + _reindent(snippet, child) + "\n")
        return Splice(rel, target.close_start, target.close_start, _reindent(snippet, ""))
    raise EditError(f"unknown drop position {where!r}")


def duplicate(rel: str, idx: FileIndex, at: int) -> list[Splice]:
    node = element(idx, at)
    return [
        _insertion(
            rel, idx, node, "after", idx.text[node.start : node.end], _indent(idx.text, node)
        )
    ]


def insert(rel: str, idx: FileIndex, at: int, where: str, snippet: str) -> list[Splice]:
    return [_insertion(rel, idx, element(idx, at), where, snippet)]


def move(rel: str, idx: FileIndex, at: int, target_at: int, where: str) -> list[Splice]:
    node = element(idx, at)
    target = element(idx, target_at)
    if target is node or node.start <= target.start < node.end:
        raise EditError("an element cannot move into itself")
    removal = delete(rel, idx, at)[0]
    insertion = _insertion(
        rel, idx, target, where, idx.text[node.start : node.end], _indent(idx.text, node)
    )
    if removal.start < insertion.start < removal.end:
        insertion = Splice(rel, removal.end, removal.end, insertion.text)
    return [removal, insertion]


def set_setting(rel: str, idx: FileIndex, key: str, value: str) -> list[Splice]:
    """Change one key in @plume with tomlkit, splicing only that section's text."""
    sec = idx.sections.get("plume")
    if sec is None:
        raise EditError("the file has no @plume section")
    if key not in ("title", "description", "lang"):
        raise EditError(f"{key} is not an editable setting")
    body = idx.text[sec.body_start : sec.end]
    doc = tomlkit.parse(body)
    doc[key] = value
    new = tomlkit.dumps(doc)
    if new == body:
        return []
    return [Splice(rel, sec.body_start, sec.end, new)]
