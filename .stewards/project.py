"""Render compact AGENTS.md maps from the Chirp steward manifest.

Shared steward generator (kida lineage); candidate for a shared package.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

MARKER = "<!-- generated from .stewards/manifest.toml — edit the manifest, not this file -->"
ROOT_LINE_LIMIT = 40
NODE_LINE_LIMIT = 15


def load_manifest(path: Path) -> dict:
    with path.open("rb") as stream:
        return tomllib.load(stream)


def _proof(invariant: dict, checks: dict[str, dict]) -> str:
    if invariant.get("verification") == "machine":
        check_id = invariant.get("enforced_by", "?")
        invoke = checks.get(check_id, {}).get("invoke")
        if invoke:
            return f"`{invoke}` (`{check_id}`)"
        return f"`{check_id}`"
    if invariant.get("evidence_file"):
        anchor = invariant.get("anchor", "")
        return f"{invariant['evidence_file']} · `{anchor}`"
    return ""


def _line(text: str) -> str:
    return " ".join(text.split())


def _protect_line(invariant: dict, checks: dict[str, dict]) -> str:
    statement = _line(invariant["statement"])
    proof = _proof(invariant, checks)
    if proof:
        return f"- {statement} {proof}"
    return f"- {statement}"


def _finish(lines: list[str], limit: int, label: str) -> str:
    text = "\n".join(lines).rstrip() + "\n"
    count = len(text.splitlines())
    if count > limit:
        raise RuntimeError(f"{label} map is {count} lines (limit {limit})")
    return text


def render_node(
    steward: dict,
    invariants: list[dict],
    checks: dict[str, dict],
    _judgment: dict,
) -> str:
    # Refusal text lives in manifest guardrails; maps stay within 15 lines.
    pov = _line(steward.get("point_of_view", ""))
    head = [MARKER, f"# Steward: {steward['id']}", pov]
    protect = ["## Protects"] if invariants else []
    protect.extend(_protect_line(invariant, checks) for invariant in invariants)
    guards = ["- " + _line(item) for item in steward.get("guardrails") or [] if str(item).strip()]
    owns = steward.get("owns") or {}
    own_lines: list[str] = []
    for key in ("tests", "code", "docs"):
        values = [value for value in owns.get(key) or [] if value]
        if values:
            rendered = ", ".join(f"`{value}`" for value in values)
            own_lines.append(f"- **{key}:** {rendered}")

    def pack(guard_count: int, owned: list[str]) -> list[str]:
        out = list(head)
        out.extend(protect)
        if guard_count:
            out.append("## Guardrails")
            out.extend(guards[:guard_count])
        if owned:
            out.append("## Owns")
            out.extend(owned)
        return out

    owned = list(own_lines)
    while True:
        guard_count = len(guards)
        while guard_count >= 0:
            lines = pack(guard_count, owned)
            if len(lines) <= NODE_LINE_LIMIT:
                return _finish(lines, NODE_LINE_LIMIT, steward["id"])
            guard_count -= 1
        if len(owned) > 1:
            owned.pop()
            continue
        if len(protect) > 2:
            protect.pop()
            continue
        break
    return _finish(pack(0, owned[:1]), NODE_LINE_LIMIT, steward["id"])


def render_root(data: dict, invariants: list[dict]) -> str:
    checks = data.get("check", {})
    lines = [
        MARKER,
        "",
        f"# Agent Constitution — {data.get('network', 'repository')}",
        "",
        "Start with this file and the nearest scoped map.",
        "Factory workflow: [contributor factory guide](docs/contributor-factory.md).",
        "Do not open `.stewards/PROTOCOL.md` or `.stewards/manifest.toml` unless the task "
        "is an explicit review/audit or steward-network maintenance.",
        "",
        "## Commands",
        "",
        "- `make preflight` — ruff, format, first-party import boundaries, the internal-import "
        "ratchet, ty, and public-API invariants.",
    ]
    for invariant in invariants:
        if invariant.get("verification") != "machine":
            continue
        check_id = invariant.get("enforced_by", "?")
        invoke = checks.get(check_id, {}).get("invoke")
        lines.append(f"- `{invoke}` (`{check_id}`)" if invoke else f"- `{check_id}`")
    lines.append("- `python .stewards/verify.py --coverage`")
    root = next((item for item in data.get("steward", []) if item.get("id") == "root"), {})
    guardrails = [_line(item) for item in root.get("guardrails") or [] if str(item).strip()]
    if guardrails:
        lines.extend(["", "## Gotchas", ""])
        lines.extend(f"- {item}" for item in guardrails)
    return _finish(lines, ROOT_LINE_LIMIT, "root")


def build_maps(data: dict) -> dict[str, str]:
    stewards = data.get("steward", [])
    grouped: dict[str, list[dict]] = {}
    for invariant in data.get("invariant", []):
        grouped.setdefault(invariant.get("steward", ""), []).append(invariant)
    maps: dict[str, str] = {}
    for steward in stewards:
        if steward["id"] == "root":
            maps[steward["path"]] = render_root(data, grouped.get("root", []))
        else:
            maps[steward["path"]] = render_node(
                steward,
                grouped.get(steward["id"], []),
                data.get("check", {}),
                data.get("judgment", {}).get(steward["id"], {}),
            )
    return maps


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_id")
    args = parser.parse_args()
    repo = args.repo.resolve()
    manifest = args.manifest or repo / ".stewards" / "manifest.toml"
    data = load_manifest(manifest)
    maps = build_maps(data)
    if args.print_id:
        steward = next(
            (item for item in data.get("steward", []) if item["id"] == args.print_id), None
        )
        if not steward:
            print(f"unknown steward: {args.print_id}", file=sys.stderr)
            return 2
        sys.stdout.write(maps[steward["path"]])
        return 0
    stale = [
        path
        for path, content in maps.items()
        if not (repo / path).exists() or (repo / path).read_text() != content
    ]
    if args.check:
        if stale:
            print("STALE maps: " + ", ".join(stale))
            return 1
        print(f"OK all {len(maps)} maps current.")
        return 0
    for path in stale:
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(maps[path], encoding="utf-8")
    print(f"projected {len(maps)} maps ({len(stale)} changed).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
