---
title: "Watch a shared SQLite list with Chirp Burrow"
description: Watch a shared SQLite list and send each authorized viewer the current rows.
weight: 25
tags: [burrow, sqlite, shapes, sse]
keywords: [Burrow, live data, SQLite, watch, reconnect, authorization, shared rows]
nav_title: "Burrow"
---

A board shows the 50 newest posts. Someone edits post 200 from last year.
Does every open tab need a fresh query for all 50 rows?

**Burrow is an experimental SQLite watcher in Chirp 0.15.1 and later.**
It uses SQLite triggers to track changes by tenant and partition, such as a board.
When an edit falls below the visible rows, Burrow can skip reading the list.
The private `chirp.data._burrow` API can change. Ordinary queries install no triggers.

## Try a watched read

[Run the self-contained SQLite example](https://github.com/lbliii/chirp/blob/main/docs/burrow.md#try-a-watched-read)
with the base package. The list holds two posts. Editing a field outside the query
leaves it clean. Renaming the oldest post leaves it below the cutoff. Hiding the newest
post brings that renamed post into view.

Start with a [[docs/build-apps/forms-data/shapes|scoped Shape]] for the rows.
Use Burrow when many readers share the same newest-first list. Keep personal
filters and per-user projections on the ordinary request path. For a single
browser filtering its own results, use [[docs/get-started/search|a normal GET]].

## Authorize every viewer

1. Protect both the initial page and the [[docs/build-apps/streaming-updates/server-sent-events|event stream]].
   Resolve the viewer, tenant and board on the server. A board ID in a URL proves nothing about access.
2. Give each subscription its own `authorize` callback. Check current permissions
   before refreshing and again before sending changed data. The caller must
   authorize direct `refresh()` calls.
3. On denial, Burrow sends an empty list to that viewer and closes the stream.
   Make the empty wrapper safe for anyone to see. Clear private content in the
   browser on connection or authorization errors too. Data already sent cannot be recalled.

## Keep audiences separate

Keep a watch on one worker and event loop, for one database, window, tenant and
partition. Everyone sharing it must see identical rows. By default, streams render
their own fragments. Share rendered rows only when the HTML is also identical.
Keep personal actions, tokens, permissions and locale-specific output private.

## Recover after a disconnect

A new connection checks access again and gets a full current list.
A slow reader can skip intermediate changes. Use a separate event log if you
need replay. With managed htmx 4, stable row IDs allow individual updates.
A change in order or membership calls for the whole list. Reconnect if a target disappears.

Call `feed.notify()` on the owning loop after a commit to wake local readers.
Polling still catches external writes. The notification carries no data or authority.

[Connect a named block](https://github.com/lbliii/chirp/blob/main/docs/burrow.md#connect-a-named-block) ·
[Row rendering and sharing limits](https://github.com/lbliii/chirp/blob/main/docs/burrow.md#render-only-changed-rows) ·
[Release notes](/chirp/releases/0.15.1/)
