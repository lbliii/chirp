---
title: "Learn Chirp by building and deploying a search page"
description: "Follow the stages from the first local search request to a running web application."
draft: false
weight: 40
lang: en
type: doc
tags: [getting-started, learning-path, curriculum]
keywords: [learning path, curriculum, onboarding, tutorial order]
category: onboarding
nav_title: "Learning Path"
---

Use the same search app for steps 1–3 and 6. Pick a larger example when you need forms or live data.

## 1. Install and verify

[[docs/get-started/installation|Set up Python 3.14+]] and install `bengal-chirp`.

## 2. Run your first app

[[docs/get-started/search|Open the search page]]. Type **ap**, then request
`/search?q=ap` directly. Find the form in the full response and the list in both.

## 3. Learn the mental model

[[docs/about/core-concepts/return-values|Choose a response]]. Compare `Page` in search with `Fragment` in [[docs/get-started/first-fragment-app|the notes form]].

[[docs/about/core-concepts/hypermedia-model|Follow a request]] from the browser to the route and back.

## 4. Learn project shape

[[docs/get-started/quickstart|Generate a project]] and [[docs/get-started/project-layout|see where]] `chirp new` puts handlers, templates, static files, and tests.

## 5. Tier 1 — basics (examples)

Run and read the standalone examples:

| Example | Teaches |
|---------|---------|
| [[docs/examples/contacts|Contacts]] | Forms, validation, `Page` / `Fragment`, OOB |
| [[docs/examples/returns-gallery|Returns gallery]] | Every return type on one page |
| [[docs/examples/sse|SSE]] | Minimal post-load updates |

Recipe collection: [[docs/tutorials/htmx-patterns|htmx Patterns]].

## 6. Validate wiring

[[docs/about/core-concepts/contracts|Contracts]] — what `chirp check` validates and why.

From the folder containing `app.py`, run the first command. Use the second to fail CI on warnings.

```bash
PYTHONPATH=. chirp check app:app
PYTHONPATH=. chirp check app:app --warnings-as-errors
```

Category reference: [[docs/quality/contracts-debugging/categories|Contract categories]].

## 7. Tier 2 — app shell (optional)

For persistent navigation see [[docs/build-apps/ui-extensions/app-shell|App shells]].

## 8. Combine forms and live updates

Follow the [[docs/tutorials/full-application-journey|full application journey]] and run the standalone Kanban example.

## 9. Ship

[[docs/quality/deployment/production|Configure Pounce and its workers]], run `chirp check --deploy` and review metrics.

---

## Where to go after this path

| I want to… | Go to… |
|------------|--------|
| Implement a feature | [[docs/build-apps|Build Apps]] |
| Migrate from Flask | [[docs/tutorials/coming-from-flask|Coming from Flask]] |
| Add auth | [[docs/tutorials/auth-login-walkthrough|Login walkthrough]] |
| Look up a symbol | [[docs/reference|Reference]] · [[docs/reference/glossary|Glossary]] |
