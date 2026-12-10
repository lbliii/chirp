# Loading and streaming state primitives

**Status:** Proposal for [chirp#1106](https://github.com/lbliii/chirp/issues/1106).
This document does not change runtime behavior. Parent epic:
[chirp#1102](https://github.com/lbliii/chirp/issues/1102).

Do not start the implementation from the issue text alone. The decisions
below are the contract to implement, and they differ from the issue where
the current code already has a primitive or where a phase cannot be
observed.

## Problem

A slow handler or a cold local model can sit between the click and the
first useful byte with nothing on screen.

What exists today:

- `Suspense` (`src/chirp/templating/returns.py`, `src/chirp/templating/suspense.py`)
  renders a shell immediately and swaps deferred blocks later. Templates
  branch on `{% if value is deferred %}`. The suspense dashboard example
  already shows skeletons without custom JavaScript.
- `EventStream` / `SSEEvent` (`src/chirp/realtime/events.py`) carry
  post-load SSE. `Fragment` yields are already framed for htmx 2 and the
  htmx 4 preview. `chirp/sse.html` owns the connection wrapper.
- `LLM.stream_events` (`src/chirp/ai/llm.py`) yields `TokenEvent`, then
  `DoneEvent`, or `ErrorEvent`. `openai_stream` (`src/chirp/ai/_providers.py`)
  yields only non-empty `delta.content` strings after the HTTP body starts.
  Ollama is one of `OPENAI_COMPAT_PROVIDERS` and uses that function.
  There is no signal for "request accepted", "response headers received",
  or "reasoning text".
- `stream_events_to_fragments` ignores every event that is not `TokenEvent`
  or `DoneEvent`.
- The Ollama example's non-streaming path renders a local
  `Thinking` spinner (`examples/standalone/ollama/templates/chat.html`,
  block `chat_pending`) and then `hx-get`s the result. The streaming path
  (`_stream_reply` in `examples/standalone/ollama/app.py`) emits
  `stream_start` and then token fragments. Nothing in that gap tells the
  reader the model is still loading.
- [chirp#1109](https://github.com/lbliii/chirp/pull/1109) is the in-flight
  example UX (loading text, thinking text, smallest installed model,
  `OLLAMA_TIMEOUT`). It is not a framework primitive. This design does not
  edit that example.

`AgentRun.stream` forwards every `stream_events` item. A new event type
passes through that loop because it only special-cases `TokenEvent` and
`DoneEvent`.

## Decisions

1. No new transport. Status HTML is a `Fragment` on the existing
   `EventStream`, or a `Suspense` shell. htmx 2 and htmx 4 stay inside
   `EventStream` and `chirp/sse.html`.
2. In-progress status is a new public event. Terminal success and failure
   stay `DoneEvent` and `ErrorEvent`.
3. `thinking` is not a timer. It is emitted only when the provider payload
   has reasoning text that is not the answer.
4. The slow non-LLM path is `Suspense` plus `{% if value is deferred %}`.
   Do not add a decorator or a new return type.
5. Stall watches, elapsed ticks, and the provider HTTP timeout stay opt-in
   or unchanged. The provider client keeps its configured request timeout (120 seconds,
   600 for Ollama, or `OLLAMA_TIMEOUT`) unless a caller passes a watch.
6. Cancel stays [chirp#939](https://github.com/lbliii/chirp/issues/939).
   Closing the browser stream is not provider cancellation.
7. Do not migrate `examples/standalone/ollama` in the implementation PR
   while #1109 is open. That migration is a follow-up that deletes the
   example's local loading copy after both land.

## `StatusEvent`

Add to `src/chirp/ai/events.py` and export it from `chirp.ai` next to
`StreamEvent`:

```python
@dataclass(frozen=True, slots=True)
class StatusEvent:
    phase: Literal["queued", "loading", "thinking", "streaming"]
    detail: str | None = None
    elapsed_ms: int | None = None
```

`StreamEvent` gains this member. `detail` is a short label such as a model
name, not a log line. `elapsed_ms` is set only by the opt-in ticker below.

`stream_events` for every provider:

| When | Event |
| --- | --- |
| Before the provider call | `StatusEvent(phase="queued")` |
| First answer token | one `StatusEvent(phase="streaming")`, then the `TokenEvent` |
| Normal end | `DoneEvent` (unchanged) |
| `AIError` | `ErrorEvent` (unchanged) |

`queued` means the handler has entered `stream_events` and has not opened
the provider response. It does not mean a server-side queue exists.

### OpenAI-compatible providers, including Ollama

`openai_stream` must keep yielding `str` answer text so `LLM.stream` stays
a string iterator. Split the SSE read into an internal part iterator that
both the string stream and `stream_events` consume:

| Part | When | Maps to |
| --- | --- | --- |
| `open` | HTTP status is 200, before the first delta | `StatusEvent(phase="loading")` |
| `reasoning` | a delta field listed below is non-empty | `StatusEvent(phase="thinking", detail=<text>)` |
| `content` | `delta.content` is non-empty | the first-token `streaming` status, then `TokenEvent` |

`loading` means the response headers were accepted and no answer text has
arrived. It is the cold-model wait on Ollama. It is not a verified
"weights are loading" signal; the OpenAI-compatible stream does not have
one.

Reasoning fields, in order, read from the delta object:
`reasoning_content`, then `reasoning`, then `thinking`. The first non-empty string wins.
Answer text stays `delta.content` only. Each reasoning delta is emitted as
both `StatusEvent(phase="thinking", detail=<text>)` and
`TokenEvent(kind="thinking")` (the Ollama example renders the live transcript
from the token). A fake SSE test feeds `reasoning_content` and asserts it
never reaches the answer: not `LLM.stream`, not the `kind="content"` tokens,
not the fragment answer text, and not the saved agent message. If a
captured Ollama payload uses another field, add that field with a fixture.
Do not infer thinking from elapsed time.

Anthropic, Gemini, and Bedrock get `queued`, `streaming` on the first
token, `DoneEvent`, and `ErrorEvent` in the first implementation. They do
not get `loading` or `thinking` until their stream loops can report the
same parts. The issue's acceptance bar is the Ollama/OpenAI-compatible
adapter.

## Fragment helper

`stream_events_to_fragments` keeps its current behavior when no status
block is passed. Add optional keyword-only arguments:

```python
status_block: str | None = None
status_key: str = "status"
```

`status` in the template context is a dict:

```python
{"phase": "loading", "detail": None, "elapsed_ms": None}
```

When `status_block` is set, each `StatusEvent` yields one `Fragment` for
that block. `TokenEvent` still updates `context_key` on `block_name`.
`ErrorEvent` yields the status block with `phase="error"` and
`detail` set to `str(event.error)`. `DoneEvent` yields it once more with
`phase="done"` so the template can clear the status line. Those two
phase strings are template values, not `StatusEvent.phase` members.

`stream_to_fragments` is unchanged. It has no lifecycle events to render.

## Template

Add `src/chirp/templating/macros/chirp/status.html`, imported explicitly:

```kida
{% from "chirp/status.html" import stream_status, pending_region %}
```

The package loader in `src/chirp/templating/integration.py` already
exposes that directory. The macro does not open an SSE connection and
does not mention htmx tier attributes. Callers keep using `sse_scope`.

`stream_status(status, retry_action="", retry_target="", cancel_url="")`
renders one region:

| `status.phase` | Visible text | Accessibility |
| --- | --- | --- |
| `queued` | `Queued` | `aria-live="polite"` |
| `loading` | `Loading` plus `detail` when set | `aria-live="polite"` |
| `thinking` | `Thinking` plus `detail` when set | `aria-live="polite"` |
| `streaming` | `Responding` | `aria-live="polite"` |
| `done` | empty | region remains, text cleared |
| `error` | `detail` | `role="alert"` |
| `cancelled` | `Cancelled` | `role="status"` |

`cancelled` is accepted by the macro so a later interrupt can fill it.
Nothing in this design emits it. [chirp#939](https://github.com/lbliii/chirp/issues/939)
owns the interrupt. `cancel_url`, when passed, is a normal link or button
in the region. The implementation must document that following it only
cancels the provider once #939 says the URL does that. Until then, callers
omit `cancel_url`.

`retry_action` and `retry_target`, when both are set, render a button that
re-posts with htmx. No new retry route.

`pending_region(label="Working")` is the non-LLM skeleton: the same polite
live region plus the `htmx-indicator` class so a slow request can also use
it as an indicator. Pair it with Suspense:

```python
return Suspense("report.html", report=build_report())
```

```kida
{% block report %}
  {% if report is deferred %}
    {{ pending_region("Building the report") }}
  {% else %}
    {{ report }}
  {% end %}
{% end %}
```

That is the 5-second report case. It needs no new return type and no
JavaScript.

## Watches

Add an optional `watch` argument on `LLM.stream_events`:

```python
@dataclass(frozen=True, slots=True)
class StreamWatch:
    stall_seconds: float | None = None
    tick_seconds: float | None = None
```

Default `None` preserves today's stream: no extra events, and the provider
client still times out at its configured request timeout.

When `tick_seconds` is set, repeat the current phase with `elapsed_ms`
updated. When `stall_seconds` is set and no part arrives in that interval,
cancel the provider iteration and yield `ErrorEvent`. The status fragment
then shows the error phase and the retry button.

Tests inject the clock. They must not sleep for a human-scale timeout.

Do not change the provider request timeouts in `_providers.py` in
this work. A caller who wants a shorter total wait sets `stall_seconds`
or, later, a separate provider-timeout change.

## Checks and examples

`chirp check` warning for "streaming route without a status region" is not
part of the first implementation. The route-to-template association is a
separate analysis, and the issue's acceptance list does not require it.

After #1109 merges, a follow-up deletes the Ollama example's local
loading and thinking copy and renders `stream_status` from
`stream_events_to_fragments`. That follow-up is what satisfies the
acceptance line about migrating the example. This proposal does not.

Server-Timing from [kida#316](https://github.com/lbliii/kida/issues/316)
can later feed first-token latency. This primitive does not read it.

## Proof the implementation PR needs

- Fake OpenAI-compatible SSE: `queued`, then `loading` before any token,
  then `thinking` from `reasoning_content`, then `streaming`, then
  `TokenEvent(kind="thinking")` carrying the reasoning, then answer
  `TokenEvent` text that does not contain the reasoning string, then
  `DoneEvent`. Run it through `stream_events` and through
  `stream_events_to_fragments` with `status_block` set.
- A hung fake iterator plus `StreamWatch(stall_seconds=...)` yields
  `ErrorEvent` without a real multi-second sleep.
- Render `stream_status` for every phase above and assert the visible
  text and `aria-live` or `role="alert"`.
- A Suspense route whose deferred value is pending on the first read
  contains `pending_region` text, and the completed swap contains the
  result. Follow `tests/test_suspense.py`.
- `uv run pytest tests/test_ai tests/test_suspense.py tests/test_sse_macros.py -q`
  plus the new tests.
- htmx 2 and htmx 4: the new macro has no tier branch. The existing
  `EventStream` framing tests stay green. No new SSE event name.

## Out of scope

- Editing `examples/standalone/ollama` or `prototypes/chirp_desktop`
  while #1109 is open.
- A cancel implementation (#939).
- Token cost (#937) and persistent conversations (#778).
- A public decorator, a new return type, or a new HTTP transport.
- Changing default provider timeouts.
