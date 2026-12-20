"""Inject HTML snippets into streamed ``text/html`` bodies before ``</body>``.

Buffered ``Response`` bodies are handled by :class:`HTMLInject`. Streaming
``StreamingResponse`` chunks need a bounded buffer so ``</body>`` split across
chunks is detected without materializing the entire body.
"""

import inspect
import re
from collections.abc import AsyncIterator, Iterator
from io import StringIO
from typing import cast

from chirp.server.streaming import close_on_abort

_SCRIPT_CHIRP_MARKER = re.compile(
    r"""<script\b[^>]*\bdata-chirp=["']([^"']+)["']""",
    re.IGNORECASE,
)


def _html_has_script_chirp_marker(html: str, chirp_value: str) -> bool:
    return any(match.group(1) == chirp_value for match in _SCRIPT_CHIRP_MARKER.finditer(html))


def _scan_script_marker(chunk: str, value: str, pending: StringIO, *, final: bool) -> bool:
    """Scan complete tags once, independently of what can already be sent.

    A script opening tag can span arbitrarily many chunks. Accumulate its
    unfinished text without repeatedly copying or searching it. On the chunk
    containing the injection target, match the entire remainder as before.
    """
    end = len(chunk) if final else chunk.rfind(">") + 1
    if end:
        complete = chunk[:end]
        if pending.tell():
            complete = pending.getvalue() + complete
            pending.seek(0)
            pending.truncate()
        if _html_has_script_chirp_marker(complete, value):
            return True

    start = end if pending.tell() else chunk.find("<", end)
    if start != -1:
        pending.write(chunk[start:])
    return False


# Stop looking for the delimiter after this many characters without a match.
_MAX_BUFFER_NO_BODY = 2 * 1024 * 1024


async def _chunks_to_async(
    chunks: Iterator[str] | AsyncIterator[str],
) -> AsyncIterator[str]:
    """Normalize sync or async chunk iterators to async iteration."""
    if inspect.isasyncgen(chunks):
        async for c in chunks:
            yield c
        return
    if isinstance(chunks, AsyncIterator):
        async for c in cast(AsyncIterator[str], chunks):
            yield c
        return
    for c in chunks:
        yield c


def _partial_start(text: str, token: str) -> int:
    """Index of the longest trailing prefix of token, or len(text) if none."""
    start = max(0, len(text) - len(token) + 1)
    while (start := text.find(token[0], start)) != -1:
        if token.startswith(text[start:]):
            return start
        start += 1
    return len(text)


async def async_stream_inject_before_body(
    chunks: Iterator[str] | AsyncIterator[str],
    *,
    snippet: str,
    before: str = "</body>",
    dedup_marker: str | None = None,
    dedup_script_chirp: str | None = None,
    full_page_only: bool = True,
) -> AsyncIterator[str]:
    """Yield HTML chunks, inserting *snippet* before the first *before* delimiter.

    If *dedup_marker* is set and appears before the first *before*, the stream is
    passed through unchanged (no double injection).

    If *dedup_script_chirp* is set, dedup requires a ``<script data-chirp="…">``
    tag with that value (avoids false positives from page content mentioning the
    marker string).

    If *before* never appears and *full_page_only* is True, the buffered tail is
    yielded as-is (same as :class:`HTMLInject` when ``</body>`` is absent).

    Only possible split literal tokens delay output. Script detection keeps
    its own unfinished tag within the same overall scan limit.
    """
    buf = ""
    size = 0
    marker_seen = False
    script_seen = False
    pending = StringIO() if dedup_script_chirp else None
    passthrough = False

    async with close_on_abort(chunks):
        async for chunk in _chunks_to_async(chunks):
            if passthrough:
                yield chunk
                continue

            size += len(chunk)
            buf += chunk
            body = buf.find(before)
            if body == -1 and size > _MAX_BUFFER_NO_BODY:
                passthrough = True
                pending = None
                yield buf
                buf = ""
                continue

            if dedup_script_chirp and pending is not None:
                script_seen = _scan_script_marker(
                    chunk, dedup_script_chirp, pending, final=body != -1
                )
                if script_seen or body != -1:
                    pending = None

            marker = buf.find(dedup_marker) if dedup_marker and not marker_seen else -1
            if body != -1:
                duplicate = marker_seen or 0 <= marker < body
                if script_seen:
                    # Compare the absolute target position, including flushed text.
                    duplicate = size - len(buf) + body > 0
                passthrough = True
                if duplicate:
                    yield buf
                else:
                    yield buf[:body] + snippet + buf[body:]
                buf = ""
            else:
                # A later chunk can complete either token. Only remember a
                # marker once its start precedes every possible delimiter.
                safe = _partial_start(buf, before)
                if dedup_marker and not marker_seen:
                    if marker != -1:
                        marker_seen = marker < safe
                    else:
                        safe = min(safe, _partial_start(buf, dedup_marker))
                if safe:
                    yield buf[:safe]
                    buf = buf[safe:]

    if not passthrough and size:
        if not full_page_only:
            buf += snippet
        if buf:
            yield buf
