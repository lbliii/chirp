---
title: "Runnable Python and htmx examples for Chirp"
description: "Start a search page, edit a contact or stream changes, then inspect the handler and template behind the example."
draft: false
weight: 100
lang: en
type: doc
tags: [examples, demos, rag, sse, streaming]
keywords: [examples, demos, rag, sse, streaming, fragments]
category: tutorial
icon: cube

cascade:
  type: doc
nav_title: "Examples"
---

## Canonical Examples

For a two-file app that runs with the published package, [[docs/get-started/search|try live search]].

The larger examples use the repository version of Chirp. With Python 3.14 and uv, run

```bash
git clone https://github.com/lbliii/chirp.git
cd chirp
uv run --group dev python examples/standalone/contacts/app.py
```

Open [Contacts](http://127.0.0.1:8000/). Edit two rows, save the first and
choose **Undo**. The second row keeps your draft.

## Learning path

| Start with | What to look for |
| --- | --- |
| [[docs/examples/contacts|Contacts]] | An editable record and its fragment response |
| [[docs/examples/returns-gallery|Returns gallery]] | How a handler chooses a response |
| [[docs/examples/suspense-dashboard|Suspense dashboard]] | First paint and deferred panels |
| [[docs/examples/sse|Server-sent events]] | Updates after a page loads |
| [[docs/examples/llm-minimal|LLM minimal]] | Streaming tokens without a remote service |
| [[docs/tutorials/full-application-journey|Full application journey]] | Persisted mutations, forms, Kanban and export |

For persistent navigation, generate `chirp new project --shell` and follow [[docs/build-apps/ui-extensions/app-shell|App shells]]. [Browse all runnable examples](https://github.com/lbliii/chirp/tree/main/examples/standalone).

## Maintaining an older app

[[docs/build-apps/ui-extensions/chirp-ui|Migrate from ChirpUI to Plume]] · [[docs/examples/contacts-shell|Contacts shell]] · [[docs/examples/kanban-shell|Kanban shell]] · [[docs/examples/lucky-cat|Lucky Cat]] · [[docs/examples/rag-demo|RAG demo]]
