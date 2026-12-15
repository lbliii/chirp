---
title: "One route, two views."
description: "A customer opens a link to the catalog. Then they change the search. The same route can return the whole page on arrival and just the matching rows as they type."
layout: page
type: doc
weight: 10
---

## Give the results a name

A route already has the query and its matches. Tell Chirp which template to render and which block contains the part that can change.

```python
return Page("search.html", "results", items=matches, query=query)
```

In the template, put the search form outside the `results` block. Set its htmx target to `#results` and use `outerHTML` so the incoming list replaces the old one.

## Follow the same URL twice

**Open the link.** A normal GET to `/search?q=ap` returns a document with the form and the list. A colleague can open that URL in a new tab.

**Type in the field.** An htmx request targeting the list gets the named block. The form stays mounted, so the cursor stays in the search field. Keep the list’s ID even when it has no matches.

## Pick the smallest useful response

Use `Template` for a whole document, `Fragment` for a dedicated partial endpoint and `Page` when both requests belong to the same URL. A block name identifies template code. A CSS selector identifies the element in the browser.

[Run the search example](/docs/get-started/search/) · [See the catalog workflow](/use-cases/catalog/)
