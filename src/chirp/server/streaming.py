"""Iterator ownership across streamed HTML middleware and ASGI sends."""

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

from anyio import CancelScope

logger = logging.getLogger("chirp.server")


@asynccontextmanager
async def close_on_abort(chunks: Iterator[str] | AsyncIterator[str]) -> AsyncIterator[None]:
    """Unwind suspended producers in the consumer's live request context."""
    try:
        yield
    except BaseException:
        # async for does not close a suspended generator when its consumer
        # is cancelled or its own downstream write/yield fails.
        try:
            if isinstance(chunks, AsyncIterator):
                aclose = getattr(chunks, "aclose", None)
                if aclose is not None:
                    with CancelScope(shield=True):
                        await aclose()
            else:
                close = getattr(chunks, "close", None)
                if close is not None:
                    close()
        except Exception:
            # A cleanup failure must not mask the original cancellation.
            logger.exception("Failed to close interrupted response stream")
        raise
