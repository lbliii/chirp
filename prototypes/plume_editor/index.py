"""Where every piece of a .plume file sits, as character offsets into the file text.

The editor keeps no model of the page. It re-reads this index from the file after
every change. Spans are [start, end) offsets into the exact file text, so a patch
built from them touches nothing outside its range.

Plume's parser keeps @layout as raw Kida text and reports line numbers only, and
Kida nodes carry a start line but no end, so the layout scan here is the editor's
own: HTML start and end tags, plus the Kida tags that open and close a body.
"""

import re
from dataclasses import dataclass, field

SECTIONS = ("plume", "data", "layout", "interactions")
_HEADER = re.compile(r"^@([A-Za-z][A-Za-z0-9_-]*)(?:[ \t]+\S.*?)?[ \t]*$", re.M)
VOID = frozenset(
    [
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    ]
)
RAW_TEXT = frozenset({"script", "style", "textarea", "title"})
KIDA_OPENERS = frozenset(
    [
        "for",
        "if",
        "block",
        "def",
        "call",
        "with",
        "capture",
        "match",
        "unless",
        "spaceless",
        "cache",
        "filter",
        "fragment",
        "region",
    ]
)
_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9:-]*")
_KIDA_WORD = re.compile(r"-?\s*([A-Za-z_]+)")
MARK = "data-plume-at"


@dataclass(slots=True)
class Section:
    name: str
    header: int  # offset of the "@" that starts the header line
    body_start: int  # first character after the header line
    end: int  # where the next section header starts, or the end of the file


@dataclass(slots=True)
class Attr:
    name: str
    start: int  # the whole attribute, name to closing quote
    end: int
    value_start: int | None  # inside the quotes; None for a bare attribute
    value_end: int | None
    dynamic: bool  # the value holds Kida


@dataclass(eq=False, slots=True)
class Node:
    kind: str  # "element" | "kida" | "root"
    tag: str
    start: int
    open_end: int  # first offset after the start tag
    close_start: int | None = None  # where the end tag starts; None if void or unclosed
    end: int = 0  # first offset after the whole node
    attrs: list[Attr] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)
    parent: Node | None = None
    in_loop: bool = False
    dynamic_tag: bool = False  # Kida inside the tag markup outside attribute values

    @property
    def has_child_nodes(self) -> bool:
        return bool(self.children)

    def attr(self, name: str) -> Attr | None:
        return next((a for a in self.attrs if a.name == name), None)

    def walk(self):
        for c in self.children:
            yield c
            yield from c.walk()


@dataclass(slots=True)
class FileIndex:
    text: str
    sections: dict[str, Section]
    root: Node  # children are the layout's top-level nodes
    elements: dict[int, Node]  # element start offset -> node

    @property
    def layout(self) -> Section | None:
        return self.sections.get("layout")

    def line_of(self, offset: int) -> int:
        return self.text.count("\n", 0, offset) + 1


def sections(text: str) -> dict[str, Section]:
    found: list[tuple[str, int, int]] = []
    in_layout = False
    for m in _HEADER.finditer(text):
        name = m.group(1)
        if name not in SECTIONS:
            continue
        found.append((name, m.start(), min(m.end() + 1, len(text))))
        in_layout = name == "layout"
    del in_layout
    out: dict[str, Section] = {}
    for i, (name, start, body) in enumerate(found):
        end = found[i + 1][1] if i + 1 < len(found) else len(text)
        out.setdefault(name, Section(name, start, body, end))
    return out


def _skip_to(text: str, i: int, close: str, end: int) -> int:
    """Index just past close, skipping quoted strings; end if it never closes."""
    quote = ""
    while i < end:
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif text.startswith(close, i):
            return i + len(close)
        i += 1
    return end


def _start_tag(text: str, i: int, end: int) -> tuple[str, int, list[Attr], bool, bool] | None:
    """Parse "<name ...>" at i. Returns tag, end offset, attrs, self_closing, dynamic."""
    m = _TAG_NAME.match(text, i + 1)
    if not m:
        return None
    tag = m.group(0).lower()
    j = m.end()
    attrs: list[Attr] = []
    dynamic = False
    while j < end:
        ch = text[j]
        if ch.isspace():
            j += 1
            continue
        if ch == ">":
            return tag, j + 1, attrs, False, dynamic
        if text.startswith("/>", j):
            return tag, j + 2, attrs, True, dynamic
        if text.startswith("{{", j) or text.startswith("{%", j):
            dynamic = True
            j = _skip_to(text, j + 2, "}}" if text[j + 1] == "{" else "%}", end)
            continue
        a0 = j
        while (
            j < end
            and not text[j].isspace()
            and text[j] not in "=>/"
            and not text.startswith("{%", j)
        ):
            j += 1
        if j == a0:
            j += 1
            continue
        name = text[a0:j].lower()
        k = j
        while k < end and text[k].isspace():
            k += 1
        if k < end and text[k] == "=":
            k += 1
            while k < end and text[k].isspace():
                k += 1
            if k < end and text[k] in "\"'":
                q = text[k]
                v0 = k + 1
                v1 = v0
                while v1 < end and text[v1] != q:
                    if text.startswith("{{", v1) or text.startswith("{%", v1):
                        v1 = _skip_to(text, v1 + 2, "}}" if text[v1 + 1] == "{" else "%}", end)
                        continue
                    v1 += 1
                value = text[v0:v1]
                attrs.append(Attr(name, a0, v1 + 1, v0, v1, "{{" in value or "{%" in value))
                j = v1 + 1
            else:
                v0 = k
                while k < end and not text[k].isspace() and text[k] != ">":
                    k += 1
                value = text[v0:k]
                attrs.append(Attr(name, a0, k, v0, k, "{{" in value or "{%" in value))
                j = k
        else:
            attrs.append(Attr(name, a0, j, None, None, False))
    return None


def index(text: str) -> FileIndex:
    secs = sections(text)
    layout = secs.get("layout")
    root = Node("root", "", 0, 0)
    elements: dict[int, Node] = {}
    if layout is None:
        return FileIndex(text, secs, root, elements)
    i, end = layout.body_start, layout.end
    root.start = root.open_end = i
    root.end = end
    stack: list[Node] = [root]

    def push(node: Node) -> None:
        node.parent = stack[-1]
        node.in_loop = node.parent.in_loop or (
            node.parent.kind == "kida" and node.parent.tag == "for"
        )
        stack[-1].children.append(node)

    while i < end:
        if text.startswith("{#", i):
            i = _skip_to(text, i + 2, "#}", end)
        elif text.startswith("{{", i):
            i = _skip_to(text, i + 2, "}}", end)
        elif text.startswith("{%", i):
            close = _skip_to(text, i + 2, "%}", end)
            m = _KIDA_WORD.match(text, i + 2)
            word = m.group(1) if m else ""
            if word in KIDA_OPENERS:
                node = Node("kida", word, i, close)
                if word == "for":
                    node.in_loop = True
                push(node)
                if word == "for":
                    node.in_loop = True
                stack.append(node)
            elif word == "end" or word.startswith("end"):
                while len(stack) > 1:
                    node = stack.pop()
                    node.close_start, node.end = i, close
                    if node.kind == "kida":
                        break
            elif word == "raw":
                close = _skip_to(text, close, "{% end", end)
            i = close
        elif text.startswith("<!--", i):
            i = _skip_to(text, i + 4, "-->", end)
        elif text.startswith("</", i):
            m = _TAG_NAME.match(text, i + 2)
            close = _skip_to(text, i + 2, ">", end)
            if m:
                tag = m.group(0).lower()
                if any(n.kind == "element" and n.tag == tag for n in stack[1:]):
                    while len(stack) > 1:
                        node = stack.pop()
                        node.close_start, node.end = i, close
                        if node.kind == "element" and node.tag == tag:
                            break
            i = close
        elif text[i] == "<" and (parsed := _start_tag(text, i, end)) is not None:
            tag, open_end, attrs, self_closing, dynamic = parsed
            node = Node("element", tag, i, open_end, attrs=attrs, dynamic_tag=dynamic)
            push(node)
            elements[i] = node
            if self_closing or tag in VOID:
                node.end = open_end
            elif tag in RAW_TEXT:
                k = text.find("</" + tag, open_end, end)
                k = end if k < 0 else k
                node.close_start = k
                node.end = _skip_to(text, k, ">", end)
                open_end = node.end
            else:
                stack.append(node)
            i = open_end
        else:
            i += 1
    while len(stack) > 1:
        node = stack.pop()
        node.end = end
    return FileIndex(text, secs, root, elements)


def mark(text: str, file_id: int) -> str:
    """The file with data-plume-at="file:offset" added to every plain start tag in @layout.

    Only for the editor's render. No newline is added, so Kida's line numbers hold.
    """
    idx = index(text)
    cuts: list[tuple[int, str]] = []
    for start, node in idx.elements.items():
        if node.dynamic_tag or node.attr(MARK):
            continue
        pos = node.open_end - (2 if text[node.open_end - 2 : node.open_end] == "/>" else 1)
        cuts.append((pos, f' {MARK}="{file_id}:{start}"'))
    out = text
    for pos, ins in sorted(cuts, reverse=True):
        out = out[:pos] + ins + out[pos:]
    return out
