---
title: "How Chirp serves HTML from Python"
description: "Explore the framework design, compare it with other web frameworks and see how requests run concurrently."
draft: false
weight: 2
lang: en
type: doc
tags: [about, architecture, philosophy]
keywords: [python web framework, architecture, comparison, thread-safety, htmx]
category: explanation
icon: info

cascade:
  type: doc
nav_title: "About"
---

Chirp fits apps where Python already has the data and the browser can use
rendered HTML. [[docs/get-started/search|Try a search page]] to see whether
that fits your project.

- **Choosing a framework** · [[docs/about/comparison|Compare alternatives]] and [[docs/about/non-goals|check the limits]].
- **Understanding a request** · Start with [[docs/about/core-concepts|Core Concepts]], then follow the [[docs/about/architecture|architecture]].
- **Sharing state** · Review [[docs/about/thread-safety|thread safety]] before sharing objects across requests.
- **Design decisions** · Read the [[docs/about/philosophy|philosophy]] and meet the [[docs/about/ecosystem|Bengal projects]].
