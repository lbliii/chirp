"""Route handlers may return Chirp's public response objects."""

from pathlib import Path

import pytest

from chirp import App, FileResponse
from chirp.http.response import StreamingResponse
from chirp.testing import TestClient


@pytest.mark.asyncio
async def test_route_returning_streaming_response_streams_chunks() -> None:
    app = App()

    @app.route("/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(chunks=iter(["hello", " ", "world"]))

    async with TestClient(app) as client:
        response = await client.get("/stream")

    assert response.status == 200
    assert response.text == "hello world"


@pytest.mark.asyncio
async def test_route_returning_file_response_serves_file(tmp_path: Path) -> None:
    target = tmp_path / "note.txt"
    target.write_text("file-body")
    app = App()

    @app.route("/file")
    def file() -> FileResponse:
        return FileResponse(path=target, content_type="text/plain; charset=utf-8")

    async with TestClient(app) as client:
        response = await client.get("/file")

    assert response.status == 200
    assert response.text == "file-body"
