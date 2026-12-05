"""Request-owned replay storage for multipart input."""

from collections.abc import AsyncIterator
from tempfile import SpooledTemporaryFile

from chirp._internal.asgi import Receive, Scope
from chirp.errors import PayloadTooLarge

CHUNK_SIZE = 64 * 1024


def check_body_size(size: int, limit: int | None) -> None:
    if limit is not None and size > limit:
        raise PayloadTooLarge(f"Request body exceeds the maximum size of {limit} bytes.")


class MultipartReplay:
    """Retain wire bytes once. A parser retry can resume after the cached prefix."""

    def __init__(self, receive: Receive, threshold: int, limit: int | None) -> None:
        self._receive = receive
        self._threshold = threshold
        self._limit = limit
        # Request teardown owns this file across form parsing and raw replay.
        self._file = SpooledTemporaryFile(max_size=threshold)  # noqa: SIM115
        self.size = 0
        self.complete = False

    def _check_readable(self) -> None:
        # Preserve the outer limit on a retry, even after closing the file.
        check_body_size(self.size, self._limit)
        if self._file.closed:
            raise ValueError("Cannot replay a request body interrupted before completion.")

    async def _append_message(self) -> bytes:
        try:
            return self._record(await self._receive())
        except BaseException:
            self.close()
            raise

    def _record(self, message: Scope) -> bytes:
        if message["type"] == "http.disconnect":
            raise ConnectionError("Client disconnected before the multipart body was complete.")
        chunk = message.get("body", b"")
        self.size += len(chunk)
        check_body_size(self.size, self._limit)
        # A server may deliver one large message. Roll before writing it so
        # SpooledTemporaryFile never copies the entire message into BytesIO.
        if self.size > self._threshold:
            self._file.rollover()
        self._file.write(chunk)
        self.complete = not message.get("more_body", False)
        return chunk

    async def chunks(self) -> AsyncIterator[bytes]:
        self._check_readable()
        self._file.seek(0)
        remaining = self.size
        while remaining:
            chunk = self._file.read(min(remaining, CHUNK_SIZE))
            remaining -= len(chunk)
            yield chunk
        while not self.complete:
            # Save the whole message before yielding. The parser may stop in the
            # middle of it and a later body() must still recover the exact bytes.
            chunk = await self._append_message()
            if chunk:
                yield chunk

    async def read(self) -> bytes:
        self._check_readable()
        self._file.seek(0, 2)
        while not self.complete:
            await self._append_message()
        self._file.seek(0)
        return self._file.read()

    def prefix(self, limit: int) -> tuple[bytes, int] | None:
        if not self.complete:
            return None
        position = self._file.tell()
        self._file.seek(0)
        try:
            return self._file.read(slice(None, limit).indices(self.size)[1]), self.size
        finally:
            self._file.seek(position)

    def close(self) -> None:
        self._file.close()
