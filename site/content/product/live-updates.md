---
title: "What arrives next?"
description: "A dashboard needs a useful first screen while reports load. A shared board needs to hear about changes after the page is open. Chirp handles both timelines."
layout: page
type: doc
weight: 30
---

## While the page loads

Use `Stream` when the order is known, such as a report with a header followed by rows. Use `Suspense` when independent sections finish in an unpredictable order.

```python
return Suspense(
    "dashboard.html",
    revenue=load_revenue(),
    orders=load_orders(),
)
```

Render a placeholder for each deferred value. The browser can display the shell first, then fill the slots over that response. Try the [dashboard example](/docs/examples/suspense-dashboard/) to see the template.

## After the page loads

For a notification feed, return an `EventStream` from a separate route. An async generator yields events, including rendered fragments. The browser listens for them and updates the target when the server has news.

Decide what a reconnecting reader needs to recover. If missing an event would leave an incorrect total, fetch a fresh snapshot on reconnect or implement replay in the application.

For a shared SQLite list, [Burrow](/docs/build-apps/streaming-updates/burrow/) checks each viewer’s access and sends a fresh list on reconnect. Its API is experimental.

## When a click is enough

If only the current user can change a filter, a normal request for a fragment is simpler. Reserve long-lived connections for updates that arrive independently of that user.

[Explore server-sent events](/docs/build-apps/streaming-updates/server-sent-events/) · [Design a dashboard](/use-cases/dashboard/)
