---
title: Examples
description: Runnable Chirp applications organized by the framework surface they teach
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
---

## Canonical Examples

Run an example from the repository root with `PYTHONPATH=src python examples/standalone/contacts/app.py`. Each app owns its templates and static assets.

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

[[docs/build-apps/ui-extensions/chirp-ui|Migration guide]] · [[docs/examples/contacts-shell|Contacts shell]] · [[docs/examples/kanban-shell|Kanban shell]] · [[docs/examples/lucky-cat|Lucky Cat]] · [[docs/examples/rag-demo|RAG demo]]
