---
title: Introduction
order: 1
category: Getting Started
description: Learn what this app does and how it works.
---
# Introduction

This example app demonstrates `chirp.docs` — a module that serves
hand-written markdown alongside auto-generated API reference, all
from a single `DocsPlugin` mount.

## Features

- Browse hand-written guides under **Getting Started** and **Guides**
- Auto-generated route and tool reference under **API Reference**
- Full-text search via the sidebar input
- Fragment navigation (htmx) for instant page swaps
- MCP tools (`search_docs`, `get_doc`, `list_docs`) for AI agents

## Quick Start

```python
from chirp import App, AppConfig
from chirp.docs import DocsPlugin

app = App(AppConfig(htmx=True, managed_assets="bundle"))
app.mount("/docs", DocsPlugin(content_dir="content"))
app.run()
```

## Editing guides

With `debug=True` and `.md` in `reload_include`, the next docs request picks up
Markdown edits, additions and deletions. For automatic browser refresh, keep
the content under a watched directory or add it to `reload_dirs`. Production
loads the collection at startup.
