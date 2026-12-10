"""Unified stream events for LLM and agent loops.

All streaming paths (``LLM.stream_events``, ``AgentRun.stream``) yield this
union. Distinct from ``chirp.tools.events.ToolCallEvent``, which fires after
a tool handler completes for activity dashboards.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from chirp.ai.errors import AIError


@dataclass(frozen=True, slots=True)
class StatusEvent:
    """In-progress phase for a slow handler or model stream.

    Terminal success and failure stay :class:`DoneEvent` and
    :class:`ErrorEvent`. ``detail`` is a short label, such as reasoning text,
    not a log line. ``elapsed_ms`` is set only when :class:`StreamWatch`
    repeats the current phase. ``queued`` means :meth:`~chirp.ai.LLM.stream_events`
    has started and has not opened the provider response. ``loading`` means
    the provider accepted the response headers and no answer text has arrived.
    ``thinking`` is reasoning text from the provider payload, not a timer.
    """

    phase: Literal["queued", "loading", "thinking", "streaming"]
    detail: str | None = None
    elapsed_ms: int | None = None


@dataclass(frozen=True, slots=True)
class StreamWatch:
    """Opt-in stall and elapsed-time watch for :meth:`~chirp.ai.LLM.stream_events`.

    With no intervals set, the stream emits the same provider parts as an
    unwatched call and the provider client still times out at its configured request timeout.
    ``tick_seconds`` repeats the current :class:`StatusEvent` phase with
    ``elapsed_ms`` filled in. ``stall_seconds`` cancels the provider iteration
    and surfaces :class:`ErrorEvent` when no provider part arrives in that
    interval. Closing the browser stream does not cancel the provider.
    Request cancellation is issue #939.
    """

    stall_seconds: float | None = None
    tick_seconds: float | None = None

    def __post_init__(self) -> None:
        if self.stall_seconds is not None and self.stall_seconds < 0:
            msg = "StreamWatch.stall_seconds must be greater than or equal to 0"
            raise ValueError(msg)
        if self.tick_seconds is not None and self.tick_seconds <= 0:
            msg = "StreamWatch.tick_seconds must be greater than 0"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class TokenEvent:
    """Incremental text token from the model.

    ``kind`` is ``content`` for the reply and ``thinking`` for reasoning the
    provider streams separately (Ollama's ``delta.reasoning``). Thinking text
    is for the live transcript, not the stored assistant message.
    """

    text: str
    kind: str = "content"


@dataclass(frozen=True, slots=True)
class StreamToolCallEvent:
    """Model requested a tool invocation (pending dispatch)."""

    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StreamToolResultEvent:
    """Tool dispatch completed (success or handler error string)."""

    call_id: str
    result: Any
    error: str | None = None


@dataclass(frozen=True, slots=True)
class StreamToolApprovalEvent:
    """Tool call paused until a human approves or denies via web UI."""

    approval_id: str
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ErrorEvent:
    """Provider or framework error surfaced on the stream."""

    error: AIError


@dataclass(frozen=True, slots=True)
class DoneEvent:
    """Stream finished normally."""

    tokens_out: int | None = None


type StreamEvent = (
    StatusEvent
    | TokenEvent
    | StreamToolCallEvent
    | StreamToolResultEvent
    | StreamToolApprovalEvent
    | ErrorEvent
    | DoneEvent
)
