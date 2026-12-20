---
title: Core Concepts
description: How Chirp chooses a response, checks templates and starts an app.
draft: false
weight: 60
lang: en
type: doc
tags: [concepts, architecture, fundamentals, return-values]
keywords: [app, lifecycle, return values, configuration, concepts]
category: explanation
icon: book-open
---

In the [[docs/get-started/search|search example]], a Python handler returns
`Page`. Chirp reads the request to decide how much HTML to send.

- [[docs/about/core-concepts/return-values|Choose a response]] for a document, a fragment or a stream.
- [[docs/about/core-concepts/hypermedia-model|Follow a request]] from the browser to a handler and back.
- [[docs/about/core-concepts/contracts|Check routes and templates]] for missing connections.
- [[docs/about/core-concepts/configuration|Configure the app]] and see [[docs/about/core-concepts/app-lifecycle|when setup freezes]].
