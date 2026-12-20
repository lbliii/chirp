"""Tests for chirp.server.sender response emission rules."""

import pytest

from chirp.http.response import Response
from chirp.server.sender import send_response


class TestSendResponseNoBodyStatuses:
    @pytest.mark.asyncio
    async def test_204_drops_body_and_sets_zero_content_length(self) -> None:
        messages: list[dict] = []

        async def send(message: dict) -> None:
            messages.append(message)

        # Even if a handler accidentally attaches body content, sender must
        # enforce RFC no-body semantics for 204.
        response = Response("unexpected-body").with_status(204)
        await send_response(response, send)

        assert messages[0]["type"] == "http.response.start"
        headers = dict(messages[0]["headers"])
        assert headers[b"content-length"] == b"0"

        assert messages[1]["type"] == "http.response.body"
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
