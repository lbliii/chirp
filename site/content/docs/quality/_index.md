---
title: Quality and Operations
description: Contract checks, testing, debugging, deployment, and production operations for Chirp apps
draft: false
weight: 20
lang: en
type: doc
tags: [quality, contracts, testing, deployment, operations]
keywords: [chirp, app check, tests, deployment, pounce, operations]
category: guide
icon: check-circle

cascade:
  type: doc
---

- **An update went missing.** [[docs/quality/contracts-debugging/debugging-swaps|Debug the swap]] or [[docs/quality/contracts-debugging|check the route and template]].
- **A change needs a regression test.** Use [[docs/quality/testing/test-client|TestClient]] to request a page and its fragment. See [[docs/quality/testing|testing guides]] for stream assertions.
- **The app is ready to deploy.** Review [[docs/quality/deployment/auth-hardening|authentication settings]] and [[docs/quality/deployment|deployment options]].
