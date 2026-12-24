---
title: Chirp in the Bengal stack
description: How Chirp connects to the other Python libraries and when to use each one.
weight: 50
tags: [about, ecosystem]
---

Chirp routes a request to a Python function. Kida renders the response and Pounce serves it over HTTP. For optional Markdown support, install `bengal-chirp[markdown]`.

## Choose a starting point

- [Publish documentation with Furatena](https://github.com/lbliii/furatena) to turn a guide into HTML, Markdown and a searchable catalog.
- [Build a web app with Chirp](https://lbliii.github.io/chirp/) to serve a page and update individual parts of it from Python.

## Work on a single layer

| Task | Project |
| --- | --- |
| Render components with named slots | [Kida](https://lbliii.github.io/kida/) |
| Serve an ASGI app | [Pounce](https://lbliii.github.io/pounce/) |
| Parse Markdown into a typed tree | [Patitas](https://lbliii.github.io/patitas/) |
| Highlight code | [Rosettes](https://lbliii.github.io/rosettes/) |
| Drive QUIC and HTTP/3 | [Zoomies](https://lbliii.github.io/zoomies/) |
| Expose a command to a terminal and an MCP client | [Milo](https://lbliii.github.io/milo-cli/) |
| Validate and render a page from a single file | [Plume](https://github.com/lbliii/plume) |

Plume is the replacement for the archived ChirpUI component library. Shared markup lives in `_components/` as `{% def %}` blocks, shells live in `_layout.plume`, and Chirp mounts a tree with `PlumeRoutes` or individual files with `PlumePlugin`. See [[docs/build-apps/ui-extensions/chirp-ui|Migrate from ChirpUI to Plume]].
