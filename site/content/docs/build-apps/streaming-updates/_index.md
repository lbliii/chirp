---
title: Streaming and Updates
description: Streaming HTML, Suspense, Server-Sent Events, and reactive updates
draft: false
weight: 40
lang: en
type: doc
tags: [streaming, suspense, sse, real-time]
keywords: [streaming, html, sse, server-sent-events, real-time, chunked]
category: guide
icon: zap

cascade:
  type: doc
---

When does the browser need new HTML?

| When | Use |
| --- | --- |
| A visitor types or clicks | [[docs/build-apps/html-fragments/fragments|Page or Fragment]] for a single response |
| A long report loads in order | [[docs/build-apps/streaming-updates/html-streaming|Stream]] for successive sections |
| Dashboard panels finish out of order | [[docs/examples/suspense-dashboard|Suspense]] for placeholders and replacements |
| A job progresses after the page opens | [[docs/build-apps/streaming-updates/server-sent-events|EventStream]] for server-sent events |
| One value appears in several places | [[docs/build-apps/streaming-updates/signals|Signals]] to update each copy |
| A write changes several blocks | [[docs/build-apps/streaming-updates/reactive-system|Reactive updates]] to render affected blocks |

## Live data

For a shared SQLite list, [[docs/build-apps/streaming-updates/burrow|Burrow]] can skip
reads when an edit falls outside the newest rows. The API is experimental.
Authorize every viewer separately and send the current list on reconnect.

[[docs/build-apps/streaming-updates/realtime-decision-tree|Compare transports]] ·
[[docs/build-apps/streaming-updates/sse-patterns|SSE patterns]] ·
[[docs/build-apps/streaming-updates/streaming-answers|Stream an answer]]
