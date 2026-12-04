"""Build and query an opt-in Graphify source map of committed Chirp code.

The first build may need network access for uv to obtain standard CPython 3.13
and the pinned Graphify package. Queries read the local index.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = PurePosixPath("src/chirp")
INDEX = Path(".chirp-source-map/graph.json")
GRAPHIFY_VERSION = "0.9.112"
# Graphify's native parsers need standard wheels independent of Chirp's 3.14t environment.
GRAPHIFY_PYTHON = "cpython@3.13"
INDEX_SCHEMA = 1
CODE_SUFFIXES = {".py", ".js"}
RELATIONS = {"calls", "imports", "uses", "references"}


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *args])


def head(root: Path) -> str:
    return git(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()


def snapshot(root: Path, revision: str, target: Path) -> set[str]:
    """Materialize only regular Python and JavaScript files from a Git snapshot."""
    archive = git(root, "archive", "--format=tar", revision, str(SOURCE))
    paths = set()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            if (
                member.isfile()
                and path.is_relative_to(SOURCE)
                and ".." not in path.parts
                and path.suffix in CODE_SUFFIXES
            ):
                tar.extract(member, target, filter="data")
                paths.add(path.relative_to(SOURCE).as_posix())
    return paths


def graphify_env(work: Path) -> dict[str, str]:
    # Preserve only executable/temp locations and uv's local cache settings.
    keys = (
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "UV_CACHE_DIR",
        "UV_PYTHON_INSTALL_DIR",
        "UV_PYTHON_DOWNLOADS",
        "UV_OFFLINE",
    )
    env = {key: os.environ[key] for key in keys if key in os.environ}
    return {
        **env,
        "UV_DEFAULT_INDEX": "https://pypi.org/simple",
        "UV_NO_CONFIG": "1",
        "UV_TOOL_DIR": str(work / "uv-tools"),
    }


def build(root: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("Install uv to build the optional source map.")
    revision = head(root)
    index = root / INDEX
    index.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="chirp-source-map-") as scratch:
        work = Path(scratch)
        paths = snapshot(root, revision, work)
        try:
            subprocess.run(
                [
                    uv,
                    "tool",
                    "run",
                    "--python",
                    GRAPHIFY_PYTHON,
                    "--from",
                    f"graphifyy=={GRAPHIFY_VERSION}",
                    "graphify",
                    "extract",
                    str(work / SOURCE),
                    "--code-only",
                    "--no-cluster",
                    "--max-workers",
                    "2",
                    "--out",
                    str(work / "output"),
                ],
                cwd=work,
                env=graphify_env(work),
                check=True,
            )
        except subprocess.CalledProcessError as exc:
            raise ValueError(
                f"Graphify build failed (exit {exc.returncode}). See uv's diagnostic above. "
                "The first build may need network access for standard CPython 3.13 and PyPI. "
                "If interpreter discovery fails, run uv python install 3.13 or put standard 3.13 on PATH."
            ) from exc
        graph = json.loads((work / "output/graphify-out/graph.json").read_text(encoding="utf-8"))
        # Graphify paths in this extraction are relative to the scanned src/chirp root.
        nodes = {
            node["id"]: [node["label"], node["source_file"], node.get("source_location")]
            for node in graph["nodes"]
            if node.get("source_file") in paths
        }
        if not nodes:
            raise ValueError("Graphify returned no anchors for the committed source snapshot.")
        edges = [
            [edge[key] for key in ("source", "target", "relation", "confidence")]
            + [edge.get("source_file"), edge.get("source_location")]
            for edge in graph["edges"]
            if edge.get("relation") in RELATIONS
            and edge.get("source") in nodes
            and edge.get("target") in nodes
            and edge.get("source_file") in paths
        ]
        record = {
            "schema": INDEX_SCHEMA,
            "revision": revision,
            "graphify": GRAPHIFY_VERSION,
            "nodes": nodes,
            "edges": edges,
        }
        # Publish the revision and the graph together after a successful build.
        with TemporaryDirectory(prefix=".build-", dir=index.parent) as staging:
            pending = Path(staging) / index.name
            pending.write_text(json.dumps(record), encoding="utf-8")
            pending.replace(index)
    print(f"Indexed {len({node[1] for node in nodes.values()})} files at {revision[:12]}.")


def location(file: str, line: str | None) -> str:
    path = str(SOURCE / file)
    return f"{path}:{line.removeprefix('L')}" if line else path


def neighbors(root: Path, file: str, symbol: str | None) -> list[str]:
    path = PurePosixPath(file)
    if not path.is_relative_to(SOURCE) or ".." in path.parts or path.suffix not in CODE_SUFFIXES:
        raise ValueError(f"Use a repository-relative Python or JavaScript path under {SOURCE}.")

    index = root / INDEX
    if not index.is_file():
        raise ValueError("No source map. Run python scripts/source_map.py build.")
    graph = json.loads(index.read_text(encoding="utf-8"))
    revision = head(root)
    if graph.get("schema") != INDEX_SCHEMA or graph.get("graphify") != GRAPHIFY_VERSION:
        raise ValueError("Source map format changed. Run python scripts/source_map.py build.")
    if graph.get("revision") != revision:
        raise ValueError("Source map is stale for HEAD. Run python scripts/source_map.py build.")

    nodes = graph["nodes"]
    relative = path.relative_to(SOURCE).as_posix()
    anchors = {
        node_id
        for node_id, (label, source, _) in nodes.items()
        if source == relative and (symbol is None or label.removesuffix("()") == symbol)
    }
    if not anchors:
        raise ValueError(f"No indexed anchor for {file}" + (f" ({symbol})." if symbol else "."))
    if symbol and len(anchors) > 1:
        candidates = ", ".join(sorted(location(*nodes[node_id][1:]) for node_id in anchors))
        raise ValueError(f"Symbol {symbol!r} is ambiguous in {file}. Candidates: {candidates}.")

    output = [f"Committed snapshot {revision[:12]} · Graphify {GRAPHIFY_VERSION}"]
    if symbol:
        node = nodes[next(iter(anchors))]
        output.append(f"Anchor {node[0]} at {location(*node[1:])}")
    else:
        output.append(f"File {path}")

    def describe(edge: list[Any]) -> str:
        source, target, relation, confidence, evidence_file, evidence_line = edge
        return (
            f"{nodes[source][0]} ({location(*nodes[source][1:])}) "
            f"--{relation} [{confidence}]--> {nodes[target][0]} "
            f"({location(*nodes[target][1:])}) at {location(evidence_file, evidence_line)}"
        )

    edges = graph["edges"]
    incoming = [edge for edge in edges if edge[1] in anchors and edge[0] not in anchors]
    outgoing = [edge for edge in edges if edge[0] in anchors and edge[1] not in anchors]
    callers = {edge[0] for edge in incoming if edge[2] == "calls"}
    siblings = (
        [
            edge
            for edge in edges
            if edge[0] in callers and edge[2] == "calls" and edge[1] not in anchors
        ]
        if symbol
        else []
    )
    for heading, matches in (
        ("Incoming", incoming),
        ("Outgoing", outgoing),
        ("Other calls from callers", siblings),
    ):
        if matches:
            output.extend([f"\n{heading}", *sorted({describe(edge) for edge in matches})])
    if not (incoming or outgoing):
        output.append("No indexed neighbors. Use scoped source search for other leads.")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="index committed Python and JavaScript at HEAD using uv")
    query = commands.add_parser(
        "neighbors", help="show neighbors of a file or exact symbol at HEAD"
    )
    query.add_argument("file")
    query.add_argument("--symbol")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            build(ROOT)
        else:
            print("\n".join(neighbors(ROOT, args.file, args.symbol)))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"Source map: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
