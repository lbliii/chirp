"""The Plume visual editor: a Chirp app over one route tree.

    uv run python -m prototypes.plume_editor.app prototypes/plume_editor/sample/store

The canvas is the worker's real render in an iframe. Every edit is a splice to a
.plume file, then the frame reloads from disk.
"""

import argparse
import json
from pathlib import Path

from chirp import App, AppConfig, Request, Response

from .edits import EditError
from .patches import StaleFileError
from .workspace import Workspace

ROOT = Path(__file__).resolve().parent
FRAME_POLICY = "script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"


def _json(data: object, status: int = 200) -> Response:
    return Response(json.dumps(data), status=status, content_type="application/json")


def create_app(ws: Workspace) -> App:
    app = App(config=AppConfig(static_dir=ROOT / "static", safe_target=False, sse_lifecycle=False))

    @app.route("/")
    def home():
        return Response((ROOT / "static" / "editor.html").read_text(encoding="utf-8"))

    @app.route("/api/state")
    def state(request: Request):
        url = request.query.get("route", "/") or "/"
        ws.history.drop_stale()
        try:
            files = ws.route_files(url)
        except Exception:
            url, files = "/", ws.route_files("/")
        rendered = ws.render(url)
        return _json(
            {
                "route": url,
                "routes": ws.routes(),
                "files": files,
                "ids": ws.plume_files(),
                "problems": rendered.get("issues", []),
                "error": None if rendered.get("ok") else rendered.get("error"),
                "undo": len(ws.history.undo_stack),
                "redo": len(ws.history.redo_stack),
                "hashes": ws.hashes(),
                "title": ws.index(files[-1]).text.split("\n", 3)[1:2],
            }
        )

    @app.route("/frame")
    def frame(request: Request):
        url = request.query.get("route", "/") or "/"
        reply = ws.render(url)
        body = (
            reply["html"]
            if reply.get("ok")
            else f"<!doctype html><p style='font:14px system-ui;color:#a33'>{_escape(reply.get('error') or 'render failed')}</p>"
        )
        return Response(body).with_header("Content-Security-Policy", FRAME_POLICY)

    @app.route("/api/node")
    def node(request: Request):
        try:
            return _json(ws.describe(request.query["file"], int(request.query["at"])))
        except (EditError, KeyError, ValueError) as e:
            return _json({"error": str(e)}, 404)

    @app.route("/api/layers")
    def layers(request: Request):
        return _json(ws.layers(request.query["file"]))

    @app.route("/api/source")
    def source(request: Request):
        return _json({"file": request.query["file"], "text": ws.text(request.query["file"])})

    @app.route("/api/components")
    def components():
        return _json([{"name": c.name, "title": c.title} for c in ws.components()])

    @app.route("/component")
    def component(request: Request):
        html = ws.component_preview(request.query["name"], request.query.get("route", "/") or "/")
        return Response(html).with_header("Content-Security-Policy", FRAME_POLICY)

    @app.route("/api/edit", methods=["POST"])
    async def edit(request: Request):
        try:
            return _json(ws.edit(json.loads(await request.body())))
        except StaleFileError as e:
            return _json({"error": f"{e} changed on disk; reloaded"}, 409)
        except (EditError, ValueError, KeyError, StopIteration) as e:
            return _json({"error": str(e) or type(e).__name__}, 422)

    @app.route("/api/undo", methods=["POST"])
    def undo():
        return _json({"changed": ws.undo()})

    @app.route("/api/redo", methods=["POST"])
    def redo():
        return _json({"changed": ws.redo()})

    return app


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main() -> None:
    parser = argparse.ArgumentParser(description="Plume visual editor")
    parser.add_argument("tree", type=Path, help="a Plume route tree folder")
    parser.add_argument(
        "--components",
        type=Path,
        default=None,
        help="components folder (default: _components beside the tree)",
    )
    parser.add_argument("--port", type=int, default=8077)
    args = parser.parse_args()
    create_app(Workspace(args.tree, args.components)).run(host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
