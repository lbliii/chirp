#!/usr/bin/env python3
"""Graphify baseline: component-level import health for one Python package.

Shared code-factory tool (copied verbatim into kida, chirp, pounce, milo-cli and
sunwell; candidate for a shared package). Import metrics come from a stdlib AST
scan because Graphify's import relation collapses for Python packages (see kida
docs/audit/graphify-tech-debt.md). With --graphify, also runs the pinned
Graphify extractor (graphifyy==0.9.112 on CPython 3.13 via uv) and reports node,
edge and call-hub counts.

Usage: python scripts/graphify_baseline.py --package src/kida [--graphify] [--out docs/audit/graphify-baseline.md]
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

FIRST_PARTY = ("kida", "chirp", "chirp_ui", "pounce", "milo", "sunwell", "patitas", "rosettes", "bengal")
GRAPHIFY_VERSION = "0.9.112"
PARSE_ERRORS: list[str] = []


def is_private(seg: str) -> bool:
    return seg.startswith("_") and not (seg.startswith("__") and seg.endswith("__"))


def module_name(root: Path, pkg_dir: Path, path: Path) -> str:
    rel = path.relative_to(pkg_dir.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def component(mod: str, pkg: str) -> str:
    parts = mod.split(".")
    return pkg if len(parts) == 1 else f"{pkg}.{parts[1]}"


def resolve(mod: str, is_pkg: bool, level: int, target: str | None) -> str:
    base = mod.split(".")
    if not is_pkg:
        base = base[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join(base + ([target] if target else []))


def scan(root: Path, pkg_dir: Path):
    pkg = pkg_dir.name
    mods = {}
    for path in sorted(pkg_dir.rglob("*.py")):
        if any(p in {"__pycache__"} for p in path.parts):
            continue
        mods[module_name(root, pkg_dir, path)] = path
    known = set(mods)
    imports = []  # (src_mod, dst_mod, symbol|None, line)
    for mod, path in mods.items():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            PARSE_ERRORS.append(path.as_posix())
            continue
        is_pkg = path.name == "__init__.py"
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imports.append((mod, a.name, None, node.lineno))
            elif isinstance(node, ast.ImportFrom):
                target = resolve(mod, is_pkg, node.level, node.module) if node.level else (node.module or "")
                for a in node.names:
                    full = f"{target}.{a.name}"
                    if full in known:
                        imports.append((mod, full, None, node.lineno))
                    else:
                        imports.append((mod, target, a.name, node.lineno))
    return pkg, mods, imports


def sccs(graph: dict[str, set[str]]) -> list[list[str]]:
    index, low, stack, on, out = {}, {}, [], set(), []
    counter = [0]
    sys.setrecursionlimit(10000)

    def visit(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, ()):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for v in list(graph):
        if v not in index:
            visit(v)
    return out


def run_graphify(pkg_dir: Path) -> dict | None:
    uv = shutil.which("uv")
    if not uv:
        return None
    with tempfile.TemporaryDirectory() as work:
        try:
            subprocess.run(
                [uv, "tool", "run", "--python", "cpython@3.13", "--from", f"graphifyy=={GRAPHIFY_VERSION}",
                 "graphify", "extract", str(pkg_dir), "--code-only", "--no-cluster", "--max-workers", "2",
                 "--out", str(Path(work) / "output")],
                check=True, capture_output=True, text=True, timeout=900,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            print(f"graphify failed: {exc}", file=sys.stderr)
            return None
        graph = json.loads((Path(work) / "output/graphify-out/graph.json").read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in graph["nodes"]}
    rel = Counter(e.get("relation") for e in graph["edges"])
    hubs = Counter(e["target"] for e in graph["edges"] if e.get("relation") == "calls" and e["target"] in nodes and nodes[e["target"]].get("source_file"))
    return {
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "relations": dict(rel.most_common()),
        "hubs": [(nodes[t].get("label", t), nodes[t].get("source_file", "?"), c) for t, c in hubs.most_common(10)],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", required=True, help="package directory, e.g. src/kida")
    ap.add_argument("--graphify", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    root = Path.cwd()
    pkg_dir = (root / args.package).resolve()
    pkg, mods, imports = scan(root, pkg_dir)
    known = set(mods)
    rev = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True).stdout.strip()

    comp_edges = Counter()
    mod_graph = defaultdict(set)
    comp_graph = defaultdict(set)
    fan_out_mods = defaultdict(set)
    fan_in_mods = defaultdict(set)
    private_cross = []  # (file, line, target)
    foreign_private = []  # first-party private reach into another package
    foreign = Counter()
    for src, dst, sym, line in imports:
        top = dst.split(".")[0]
        rel = mods[src].relative_to(root).as_posix()
        if top == pkg:
            dmod = dst
            while dmod and dmod not in known:
                dmod = dmod.rpartition(".")[0]
            if not dmod:
                continue
            if dmod != src:
                mod_graph[src].add(dmod)
            cs, cd = component(src, pkg), component(dmod, pkg)
            if cs != cd:
                comp_edges[(cs, cd)] += 1
                comp_graph[cs].add(cd)
                fan_out_mods[cs].add(cd)
                fan_in_mods[cd].add(cs)
                # private reach: a private segment inside the target component, or a private symbol
                tail = dst.split(".")[1:]
                if any(is_private(p) for p in tail) or (sym and is_private(sym)):
                    private_cross.append((rel, line, dst + (f".{sym}" if sym else "")))
        elif top in FIRST_PARTY:
            foreign[top] += 1
            if any(is_private(p) for p in dst.split(".")[1:]) or (sym and is_private(sym)):
                foreign_private.append((rel, line, dst + (f".{sym}" if sym else "")))

    comps = sorted({component(m, pkg) for m in mods})
    mod_cycles = sccs({m: mod_graph.get(m, set()) for m in mods})
    comp_cycles = sccs({c: comp_graph.get(c, set()) for c in comps})
    edge_total = Counter()
    for (a, b), n in comp_edges.items():
        edge_total[a] += n
    in_total = Counter()
    for (a, b), n in comp_edges.items():
        in_total[b] += n
    offenders = Counter(f for f, _, _ in private_cross + foreign_private)
    gx = run_graphify(pkg_dir) if args.graphify else None

    summary = {
        "revision": rev, "package": args.package, "modules": len(mods), "components": len(comps),
        "import_statements": len(imports), "cross_component_edges": len(comp_edges),
        "cross_component_imports": sum(comp_edges.values()), "module_cycles": len(mod_cycles),
        "largest_module_cycle": max((len(c) for c in mod_cycles), default=0),
        "component_cycles": len(comp_cycles), "private_cross_component": len(private_cross),
        "foreign_first_party_imports": dict(foreign), "foreign_private": len(foreign_private), "parse_errors": len(PARSE_ERRORS),
    }
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    L = []
    L.append("# Graphify baseline: import health")
    L.append("")
    L.append(f"Generated by \x60scripts/graphify_baseline.py --package {args.package}{' --graphify' if args.graphify else ''}\x60 at \x60{rev}\x60.")
    L.append("Import metrics come from a stdlib AST scan; Graphify's import relation collapses for Python packages, so it is used only for node, edge and call-hub counts.")
    L.append("A component is the top package or one of its direct submodules/subpackages.")
    L.append("")
    L.append("## Summary")
    L.append("")
    L.append("| Metric | Value |")
    L.append("| --- | --- |")
    for k, v in summary.items():
        if k in ("revision", "package"):
            continue
        L.append(f"| {k.replace('_', ' ')} | {v if not isinstance(v, dict) else (', '.join(f'{a}: {b}' for a, b in v.items()) or 'none')} |")
    if gx:
        L.append(f"| graphify {GRAPHIFY_VERSION} nodes / edges | {gx['nodes']} / {gx['edges']} |")
    L.append("")
    L.append("## Components by coupling (top 15)")
    L.append("")
    L.append("| Component | Fan-out (components) | Fan-in (components) | Imports out | Imports in |")
    L.append("| --- | --- | --- | --- | --- |")
    ranked = sorted(comps, key=lambda c: -(len(fan_out_mods[c]) + len(fan_in_mods[c])))
    for c in ranked[:15]:
        L.append(f"| \x60{c}\x60 | {len(fan_out_mods[c])} | {len(fan_in_mods[c])} | {edge_total[c]} | {in_total[c]} |")
    L.append("")
    L.append("## Heaviest component edges (top 10)")
    L.append("")
    for (a, b), n in comp_edges.most_common(10):
        L.append(f"- \x60{a}\x60 → \x60{b}\x60: {n}")
    L.append("")
    L.append("## Cycles")
    L.append("")
    L.append(f"- Component-level cycles: {len(comp_cycles)}")
    for c in comp_cycles[:5]:
        L.append(f"  - {len(c)} components: " + ", ".join(f"\x60{x}\x60" for x in c[:12]) + (" …" if len(c) > 12 else ""))
    L.append(f"- Module-level cycles (import-time and deferred imports alike): {len(mod_cycles)}")
    for c in sorted(mod_cycles, key=len, reverse=True)[:5]:
        L.append(f"  - {len(c)} modules: " + ", ".join(f"\x60{x}\x60" for x in c[:8]) + (" …" if len(c) > 8 else ""))
    L.append("")
    L.append("## Internal reach")
    L.append("")
    L.append(f"- Cross-component private imports inside \x60{pkg}\x60: {len(private_cross)}")
    L.append(f"- Private imports of other first-party packages (kida, chirp, pounce, milo, ...): {len(foreign_private)}")
    if foreign_private:
        for f, line, t in foreign_private[:20]:
            L.append(f"  - \x60{f}:{line}\x60 → \x60{t}\x60")
    L.append("")
    L.append("### Top offenders (files)")
    L.append("")
    for f, n in offenders.most_common(10):
        L.append(f"- \x60{f}\x60: {n}")
    if not offenders:
        L.append("- none")
    if gx:
        L.append("")
        L.append(f"## Graphify call hubs (graphifyy {GRAPHIFY_VERSION})")
        L.append("")
        L.append("Relations: " + ", ".join(f"{k}: {v}" for k, v in gx["relations"].items()))
        L.append("")
        for label, src, n in gx["hubs"]:
            L.append(f"- \x60{label}\x60 ({src}): {n} call edges")
    text = "\n".join(L) + "\n"
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
