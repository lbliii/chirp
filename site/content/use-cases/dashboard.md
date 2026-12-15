---
title: "Let the slowest report finish last."
description: "A store manager needs recent orders now. The monthly revenue query takes longer. Show the page and fill each panel as its own data arrives."
layout: page
type: doc
weight: 30
---

## Separate the shell from the reports

Keep the page title, navigation and date range in the initial HTML. Give each report a named area. The [sales dashboard example](/docs/examples/suspense-dashboard/) uses revenue, visitors and recent orders.

## Give each panel its own clock

Pass the independent awaitables to `Suspense` without awaiting the slowest one in the handler. In the template, reserve space while a value is deferred. Replace that placeholder with the result as it resolves.

Open the network panel and slow one data source. Look for a single document response, a visible shell and an orders panel that fills while revenue still shows a loading state. If everything appears together, compare delivery with and without the proxy.

## Decide how fresh the numbers need to be

A daily report can stop when the last panel fills. A dispatch screen needs new orders even after the initial load. Add an event stream for that panel and make reconnection fetch the latest state.

[Choose a streaming response](/product/live-updates/) · [Inspect the dashboard source](https://github.com/lbliii/chirp/blob/main/examples/standalone/suspense_dashboard/app.py)
