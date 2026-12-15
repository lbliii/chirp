---
title: "Move a card once."
description: "A teammate finishes a task. The card moves, both column counts change and a colleague watching the board sees the result."
layout: page
type: doc
weight: 20
---

## Open two views of the board

Start with the [Kanban example](https://github.com/lbliii/chirp/tree/main/examples/standalone/kanban). Open it in two tabs. Keep one tab still while you make a change in the other.

## Handle the edit

Accept the change on a POST route. Verify the user can make it, check the form and persist the new state. Invalid input belongs beside the field. A failed edit must leave both the board and the stored task unchanged.

Render the updated region for the person who made the change. When a counter sits outside the target, send an out-of-band fragment with the counter’s own ID so htmx can replace it too.

## Catch up the other tab

Publish the change after the write succeeds. An [event stream](/product/live-updates/) lets the second tab receive the rendered updates. The database remains the source of truth when a client reconnects.

Move a card and refresh both tabs. Compare the column totals with the visible cards, then try an invalid edit. The [full application journey](/docs/tutorials/full-application-journey/) includes the tests for these individual pieces.

[Validate task input](/product/forms/) · [Explore event patterns](/docs/build-apps/streaming-updates/sse-patterns/)
