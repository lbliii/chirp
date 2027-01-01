"""Tests for chirp.server.sender response emission rules."""

import pytest

from chirp.http.response import Response, StreamingResponse
from chirp.server.sender import send_response, send_streaming_response


class TestSendResponseNoBodyStatuses:
    @pytest.mark.asyncio
    async def test_204_drops_body_and_omits_content_length(self) -> None:
        messages: list[dict] = []

        async def send(message: dict) -> None:
            messages.append(message)

        # Even if a handler accidentally attaches body content, sender must
        # enforce RFC no-body semantics for 204. RFC 9110 §8.6 / RFC 9112 §6.3
        # also forbid Content-Length on 204.
        response = Response("unexpected-body").with_status(204)
        await send_response(response, send)

        assert messages[0]["type"] == "http.response.start"
        headers = dict(messages[0]["headers"])
        assert b"content-length" not in headers

        assert messages[1]["type"] == "http.response.body"
        assert messages[1]["body"] == b""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [100, 101, 103])
    async def test_1xx_omits_content_length(self, status: int) -> None:
        messages: list[dict] = []

        async def send(message: dict) -> None:
            messages.append(message)

        response = Response("unexpected-body").with_status(status)
        await send_response(response, send)

        headers = dict(messages[0]["headers"])
        assert b"content-length" not in headers
        assert messages[1]["body"] == b""

    @pytest.mark.asyncio
    async def test_304_drops_body_and_sets_zero_content_length(self) -> None:
        messages: list[dict] = []

        async def send(message: dict) -> None:
            messages.append(message)

        response = Response("unexpected-body").with_status(304)
        await send_response(response, send)

        headers = dict(messages[0]["headers"])
        assert headers[b"content-length"] == b"0"
        assert messages[1]["body"] == b""

    @pytest.mark.asyncio
    async def test_200_preserves_body(self) -> None:
        messages: list[dict] = []

        async def send(message: dict) -> None:
            messages.append(message)

        response = Response("ok")
        await send_response(response, send)

        headers = dict(messages[0]["headers"])
        assert headers[b"content-length"] == b"2"
        assert headers[b"x-chirp-render-intent"] == b"unknown"
        assert messages[1]["body"] == b"ok"


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("cancel", [False, True])
async def test_aborted_send_closes_iterator_without_another_write(asynchronous, cancel) -> None:
    import asyncio

    from chirp.http.response import StreamingResponse
    from chirp.server.sender import send_streaming_response

    closed = []

    def sync_chunks():
        try:
            yield "first"
        finally:
            closed.append("sync")

    async def async_chunks():
        try:
            yield "first"
        finally:
            await asyncio.sleep(0)
            closed.append("async")

    attempts = []

    async def send(message):
        if message["type"] == "http.response.body":
            attempts.append(message["body"])
            if cancel:
                raise asyncio.CancelledError
            raise BrokenPipeError

    # Hold a reference so GC cannot hide missing cleanup.
    response = StreamingResponse(async_chunks() if asynchronous else sync_chunks())
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await send_streaming_response(response, send)
    else:
        await send_streaming_response(response, send)
    assert attempts == [b"first"]
    assert closed == ["async" if asynchronous else "sync"]


async def _collect_stream(response: StreamingResponse, *, debug: bool = False) -> list[bytes]:
    bodies: list[bytes] = []

    async def send(message: dict) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            bodies.append(message["body"])

    await send_streaming_response(response, send, debug=debug)
    return bodies


class TestStreamingMidstreamErrorMarkers:
    @pytest.mark.asyncio
    async def test_html_stream_appends_error_comment(self) -> None:
        async def chunks():
            yield "<p>ok</p>"
            raise RuntimeError("mid-stream boom")

        bodies = await _collect_stream(
            StreamingResponse(chunks(), content_type="text/html; charset=utf-8")
        )
        assert bodies[0] == b"<p>ok</p>"
        assert b"<!-- chirp: render error -->" in bodies

    @pytest.mark.asyncio
    async def test_xhtml_stream_appends_error_comment(self) -> None:
        async def chunks():
            yield "<html xmlns='http://www.w3.org/1999/xhtml'></html>"
            raise RuntimeError("mid-stream boom")

        bodies = await _collect_stream(
            StreamingResponse(chunks(), content_type="application/xhtml+xml")
        )
        assert b"<!-- chirp: render error -->" in bodies

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "content_type",
        [
            "text/plain; charset=utf-8",
            "application/json; charset=utf-8",
            "text/csv; charset=utf-8",
            "text/event-stream",
            "application/octet-stream",
        ],
    )
    async def test_non_html_stream_does_not_append_html_marker(self, content_type: str) -> None:
        async def chunks():
            yield "payload"
            raise RuntimeError("mid-stream boom")

        bodies = await _collect_stream(StreamingResponse(chunks(), content_type=content_type))
        joined = b"".join(bodies)
        assert joined == b"payload"
        assert b"chirp: render error" not in joined
        assert b"chirp-error" not in joined

    @pytest.mark.asyncio
    async def test_non_html_debug_stream_does_not_append_error_div(self) -> None:
        async def chunks():
            yield '{"ok":true}'
            raise RuntimeError("mid-stream boom")

        bodies = await _collect_stream(
            StreamingResponse(chunks(), content_type="application/json; charset=utf-8"),
            debug=True,
        )
        joined = b"".join(bodies)
        assert joined == b'{"ok":true}'
        assert b"chirp-error" not in joined
        assert b"Traceback" not in joined

    @pytest.mark.asyncio
    async def test_html_debug_stream_appends_error_div(self) -> None:
        async def chunks():
            yield "<p>ok</p>"
            raise RuntimeError("mid-stream boom")

        bodies = await _collect_stream(
            StreamingResponse(chunks(), content_type="text/html; charset=utf-8"),
            debug=True,
        )
        joined = b"".join(bodies)
        assert b"<p>ok</p>" in joined
        assert b'class="chirp-error"' in joined
        assert b"mid-stream boom" in joined
