"""Unified stream events for LLM and agent loops.

All streaming paths (``LLM.stream_events``, ``AgentRun.stream``) yield this
union. Distinct from ``chirp.tools.events.ToolCallEvent``, which fires after
a tool handler completes for activity dashboards.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from chirp.ai.errors import AIError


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
    TokenEvent
    | StreamToolCallEvent
    | StreamToolResultEvent
    | StreamToolApprovalEvent
    | ErrorEvent
    | DoneEvent
)
