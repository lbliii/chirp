"""The render worker: file text in, real Plume and Kida HTML out.

Run as its own process. It reads one JSON request per line on stdin and writes one
JSON reply per line on stdout. It never reads the workspace: every request carries
the text of the files it renders, which go into a private temp folder.

Limits, because Kida's sandbox has no default caps:
* the parent kills the process when a render runs past its time limit;
* a watchdog thread ends the process when its peak memory passes the cap
  (RLIMIT_AS is also set where the OS enforces it, which macOS does not);
* sockets are disabled before any request is read, and on macOS the parent also
  starts the worker under sandbox-exec with network access denied;
* the parent starts it with an empty environment, so it holds no secrets.

This file imports nothing from the editor so it can run with python -I.
"""

import hashlib
import json
import os
import re
import resource
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path


def _lock_down(memory_mb: int) -> None:
    cap = memory_mb * 1024 * 1024
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    scale = 1 if sys.platform == "darwin" else 1024  # ru_maxrss is bytes on macOS, KiB on Linux

    def watch() -> None:
        while True:
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale > cap:
                sys.stderr.write("render worker passed its memory cap\n")
                os._exit(70)
            time.sleep(0.02)

    threading.Thread(target=watch, daemon=True).start()

    class _NoNetwork(socket.socket):
        def __init__(self, *args, **kwargs):
            raise PermissionError("the render worker has no network")

    socket.socket = _NoNetwork  # type: ignore[misc]
    socket.create_connection = lambda *a, **k: (_ for _ in ()).throw(PermissionError("no network"))  # type: ignore[assignment]


_SAFE = re.compile(r"^[A-Za-z0-9_.{}-]+(/[A-Za-z0-9_.{}-]+)*$")


def _materialize(files: dict[str, str], into: Path) -> None:
    for rel, text in files.items():
        if not _SAFE.match(rel) or ".." in rel.split("/"):
            raise ValueError(f"bad file name {rel!r}")
        p = into / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _issues(issues) -> list[dict]:
    return [
        {
            "severity": i.severity,
            "code": i.code,
            "file": i.file,
            "message": i.message,
            "hint": i.hint,
            "line": i.line,
        }
        for i in issues
    ]


def handle(req: dict) -> dict:
    from plume.page import Page
    from plume.routes import RouteTree

    kind = req.get("kind")
    if kind == "route":
        out: dict = {"ok": True}
        with tempfile.TemporaryDirectory(prefix="plume-render-") as tmp:
            root = Path(tmp)
            if req.get("check") is not None:
                _materialize(req["check"], root / "check")
                out["issues"] = _issues(RouteTree.load(root / "check").check())
            _materialize(req["files"], root / "marked")
            tree = RouteTree.load(root / "marked")
            if not tree.ok:
                return {
                    **out,
                    "ok": False,
                    "error": "the route tree has errors",
                    "issues": out.get("issues") or _issues(tree.issues),
                }
            try:
                out["html"] = tree.render(req["route"])
            except Exception as e:
                return {**out, "ok": False, "error": f"{type(e).__name__}: {e}"}
        return out
    if kind == "fragment":
        try:
            return {"ok": True, "html": Page.from_string(req["text"]).render()}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if kind == "probe":
        try:
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        except PermissionError:
            return {"ok": True, "network": "blocked", "env": sorted(os.environ)}
        return {"ok": True, "network": "open", "env": sorted(os.environ)}
    return {"ok": False, "error": f"unknown request {kind!r}"}


def main() -> None:
    _lock_down(int(sys.argv[1]) if len(sys.argv) > 1 else 512)
    out = sys.stdout
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        try:
            reply = handle(req)
        except Exception as e:
            reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        reply["id"] = req.get("id")
        reply["hash"] = hashlib.sha256(line.encode()).hexdigest()[:12]
        out.write(json.dumps(reply) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
