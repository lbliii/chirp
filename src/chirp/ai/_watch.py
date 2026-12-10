"""Stall and elapsed-time watches around a provider part iterator.

The default clock uses ``time.monotonic`` and ``asyncio.sleep``. Tests pass a
clock whose ``sleep`` advances time without a wall-clock wait.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

from chirp.ai._providers import _StreamPart
from chirp.ai.errors import AIError
from chirp.ai.events import StreamWatch

_END = object()
_TIMEOUT = object()


class StreamClock(Protocol):
    """Monotonic clock used by :class:`~chirp.ai.events.StreamWatch`."""

    def monotonic(self) -> float:
        """Return seconds from an arbitrary epoch."""

    async def sleep(self, seconds: float) -> None:
        """Wait until ``seconds`` have passed on this clock."""


class SystemStreamClock:
    """Production clock. ``sleep`` waits on the event-loop clock."""

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


SYSTEM_STREAM_CLOCK = SystemStreamClock()


@dataclass(frozen=True, slots=True)
class _Tick:
    elapsed_ms: int


async def _pump(source: AsyncIterator[_StreamPart], queue: asyncio.Queue[object]) -> None:
    try:
        async for part in source:
            await queue.put(part)
        await queue.put(_END)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        await queue.put(exc)
    finally:
        aclose = getattr(source, "aclose", None)
        if callable(aclose):
            with contextlib.suppress(Exception):  # silent: cleanup must not hide the stream error
                await aclose()


async def _wait_for_item(
    queue: asyncio.Queue[object],
    clock: StreamClock,
    timeout: float,
) -> object:
    """Return the next queued item, or ``_TIMEOUT`` when ``timeout`` elapses."""
    if timeout <= 0:
        try:
            return queue.get_nowait()
        except asyncio.QueueEmpty:
            return _TIMEOUT

    getter = asyncio.create_task(queue.get())
    sleeper = asyncio.create_task(clock.sleep(timeout))
    try:
        done, _pending = await asyncio.wait(
            {getter, sleeper},
            return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        getter.cancel()
        sleeper.cancel()
        raise

    if getter in done:
        sleeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):  # silent: the sleeper lost the race
            await sleeper
        return getter.result()

    if getter.done() and not getter.cancelled():
        return getter.result()

    getter.cancel()
    with contextlib.suppress(asyncio.CancelledError):  # silent: the getter lost the race
        await getter
    if getter.done() and not getter.cancelled():
        queue.put_nowait(getter.result())
        try:
            return queue.get_nowait()
        except asyncio.QueueEmpty:
            return _TIMEOUT
    return _TIMEOUT


def _raise_item(item: object) -> _StreamPart:
    if item is _END:
        msg = "provider iterator ended"
        raise StopAsyncIteration(msg)
    if isinstance(item, _StreamPart):
        return item
    if isinstance(item, Exception):
        raise item
    msg = f"Unexpected stream item: {item!r}"
    raise AIError(msg)


async def watch_parts(
    parts: AsyncIterator[_StreamPart],
    *,
    watch: StreamWatch | None,
    clock: StreamClock,
    started_at: float,
) -> AsyncIterator[_StreamPart | _Tick]:
    """Yield provider parts, inserting ticks and raising :class:`AIError` on stall.

    A ``None`` watch, or a watch with both intervals unset, forwards parts
    unchanged. ``stall_seconds`` is measured from the previous provider part
    (or from the start of the watch when none has arrived). ``tick_seconds``
    does not reset that stall timer.
    """
    if watch is None or (watch.stall_seconds is None and watch.tick_seconds is None):
        async for part in parts:
            yield part
        return

    queue: asyncio.Queue[object] = asyncio.Queue()
    producer = asyncio.create_task(_pump(parts, queue))
    last_part_at = clock.monotonic()
    next_tick_at = started_at + watch.tick_seconds if watch.tick_seconds is not None else None
    try:
        # Let an already-ready provider enqueue before the first deadline.
        await asyncio.sleep(0)
        while True:
            now = clock.monotonic()
            deadlines: list[tuple[float, str]] = []
            if watch.stall_seconds is not None:
                deadlines.append((last_part_at + watch.stall_seconds, "stall"))
            if next_tick_at is not None:
                deadlines.append((next_tick_at, "tick"))
            if not deadlines:
                msg = "StreamWatch has no stall or tick interval"
                raise AIError(msg)
            # Stall wins when both deadlines land on the same instant.
            deadline, reason = min(deadlines, key=lambda item: (item[0], item[1] != "stall"))
            item = await _wait_for_item(queue, clock, deadline - now)
            if item is _TIMEOUT:
                if reason == "stall":
                    seconds = watch.stall_seconds if watch.stall_seconds is not None else 0
                    msg = f"No stream data for {seconds:g}s"
                    raise AIError(msg)
                elapsed_ms = round((clock.monotonic() - started_at) * 1000)
                if watch.tick_seconds is not None:
                    next_tick_at = clock.monotonic() + watch.tick_seconds
                yield _Tick(elapsed_ms=max(elapsed_ms, 0))
                continue
            try:
                part = _raise_item(item)
            except StopAsyncIteration:
                return
            last_part_at = clock.monotonic()
            yield part
    finally:
        if not producer.done():
            producer.cancel()
        with contextlib.suppress(asyncio.CancelledError):  # silent: stall cancels the producer
            await producer
