"""One open route tree: the files on disk, their indexes, history and renders."""

import re
import threading
from dataclasses import dataclass
from pathlib import Path

from plume.routes import RouteTree

from . import edits
from .client import RenderStoppedError, RenderWorker
from .index import FileIndex, Node, index, mark
from .patches import History, Splice, digest, read_text

_STYLE = re.compile(r"<style\b[^>]*>.*?</style>", re.S | re.I)


@dataclass(frozen=True, slots=True)
class Component:
    name: str
    title: str
    snippet: str
    text: str


class Workspace:
    def __init__(
        self, tree: Path, components: Path | None = None, *, worker: RenderWorker | None = None
    ) -> None:
        self.tree = tree.resolve()
        self.components_dir = (components or self.tree.parent / "_components").resolve()
        self.worker = worker or RenderWorker()
        self.history = History(self.tree)
        self.lock = threading.RLock()

    # -- files ---------------------------------------------------------------

    def plume_files(self) -> list[str]:
        return sorted(p.relative_to(self.tree).as_posix() for p in self.tree.rglob("*.plume"))

    def data_files(self) -> list[str]:
        return sorted(p.relative_to(self.tree).as_posix() for p in self.tree.rglob("*.json"))

    def text(self, rel: str) -> str:
        return read_text(self.history.path(rel))

    def index(self, rel: str) -> FileIndex:
        return index(self.text(rel))

    def file_id(self, rel: str) -> int:
        return self.plume_files().index(rel)

    def hashes(self) -> dict[str, str]:
        return {rel: digest(self.text(rel)) for rel in [*self.plume_files(), *self.data_files()]}

    # -- routes ----------------------------------------------------------------

    def routes(self) -> list[dict]:
        tree = RouteTree.load(self.tree)
        urls, _ = tree.urls()
        out = []
        for r in tree.routes:
            sample = next((u for u in urls if tree.match(u)[0] is r), None)
            out.append(
                {"pattern": r.pattern, "url": sample, "page": r.page, "layouts": list(r.layouts)}
            )
        return out

    def route_files(self, url: str) -> list[str]:
        route, _ = RouteTree.load(self.tree).match(url)
        return [*route.layouts, route.page]

    def render(self, url: str) -> dict:
        names = self.plume_files()
        originals = {rel: self.text(rel) for rel in names}
        marked = {rel: mark(text, i) for i, (rel, text) in enumerate(originals.items())}
        data = {rel: self.text(rel) for rel in self.data_files()}
        try:
            return self.worker.request(
                {
                    "kind": "route",
                    "route": url,
                    "files": {**marked, **data},
                    "check": {**originals, **data},
                }
            )
        except RenderStoppedError as e:
            return {"ok": False, "error": str(e), "issues": []}

    # -- elements --------------------------------------------------------------

    def describe(self, rel: str, at: int) -> dict:
        idx = self.index(rel)
        node = edits.element(idx, at)
        chain: list[Node] = []
        p: Node | None = node
        while p is not None and p.kind != "root":
            chain.append(p)
            p = p.parent
        inner = edits.inner_source(idx, node)
        return {
            "file": rel,
            "at": at,
            "tag": node.tag,
            "line": idx.line_of(node.start),
            "end_line": idx.line_of(max(node.start, node.end - 1)),
            "start": node.start,
            "end": node.end,
            "in_loop": node.in_loop,
            "locked": node.dynamic_tag,
            "attrs": [
                {
                    "name": a.name,
                    "value": None
                    if a.value_start is None
                    else idx.text[a.value_start : a.value_end],
                    "dynamic": a.dynamic,
                }
                for a in node.attrs
            ],
            "text": inner,
            "path": [
                (n.tag if n.kind == "element" else "{% " + n.tag + " %}") for n in reversed(chain)
            ],
        }

    def layers(self, rel: str) -> list[dict]:
        idx = self.index(rel)

        def walk(node: Node) -> list[dict]:
            out = []
            for c in node.children:
                if c.kind == "element":
                    cls = c.attr("class")
                    label = c.tag + (
                        "." + idx.text[cls.value_start : cls.value_end].split()[0]
                        if cls
                        and cls.value_start is not None
                        and idx.text[cls.value_start : cls.value_end].split()
                        and not cls.dynamic
                        else ""
                    )
                    out.append(
                        {"at": c.start, "label": label, "loop": c.in_loop, "children": walk(c)}
                    )
                else:
                    out.append(
                        {
                            "at": None,
                            "label": "{% " + c.tag + " %}",
                            "loop": c.in_loop,
                            "children": walk(c),
                        }
                    )
            return out

        return walk(idx.root)

    # -- components -----------------------------------------------------------

    def components(self) -> list[Component]:
        if not self.components_dir.is_dir():
            return []
        out = []
        for p in sorted(self.components_dir.glob("*.plume")):
            text = read_text(p)
            idx = index(text)
            sec = idx.layout
            if sec is None:
                continue
            m = re.search(r'^title\s*=\s*"([^"]*)"', text, re.M)
            out.append(
                Component(
                    p.stem,
                    m.group(1) if m else p.stem,
                    text[sec.body_start : sec.end].strip("\n"),
                    text,
                )
            )
        return out

    def component_preview(self, name: str, url: str) -> str:
        comp = next(c for c in self.components() if c.name == name)
        styles = "".join(_STYLE.findall("".join(self.text(f) for f in self.route_files(url))))
        try:
            reply = self.worker.request({"kind": "fragment", "text": comp.text})
        except RenderStoppedError as e:
            reply = {"ok": False, "error": str(e)}
        body = reply.get("html") if reply.get("ok") else ""
        return f"<!doctype html><html><head><meta charset=utf-8>{styles}<style>body{{min-height:0;padding:14px;background:transparent}}</style></head><body>{body}</body></html>"

    # -- edits -----------------------------------------------------------------

    def edit(self, op: dict) -> dict:
        with self.lock:
            rel = op["file"]
            idx = self.index(rel)
            expected = {rel: digest(idx.text)}
            kind = op["op"]
            at = int(op.get("at", -1))
            splices: list[Splice]
            if kind == "attr":
                splices = edits.set_attr(rel, idx, at, op["name"], op.get("value"))
            elif kind == "text":
                splices = edits.set_text(rel, idx, at, op["value"])
            elif kind == "delete":
                splices = edits.delete(rel, idx, at)
            elif kind == "duplicate":
                splices = edits.duplicate(rel, idx, at)
            elif kind == "move":
                splices = edits.move(rel, idx, at, int(op["target"]), op["where"])
            elif kind == "insert":
                comp = next(c for c in self.components() if c.name == op["component"])
                splices = edits.insert(rel, idx, at, op["where"], comp.snippet)
            elif kind == "setting":
                splices = edits.set_setting(rel, idx, op["key"], op["value"])
            else:
                raise edits.EditError(f"unknown edit {kind!r}")
            if not splices:
                return {"changed": False}
            change = self.history.apply(kind, splices, expected)
            first = min(s.start for s in change.inverse)
            return {"changed": True, "file": rel, "focus": first}

    def undo(self) -> bool:
        with self.lock:
            return self.history.undo() is not None

    def redo(self) -> bool:
        with self.lock:
            return self.history.redo() is not None
