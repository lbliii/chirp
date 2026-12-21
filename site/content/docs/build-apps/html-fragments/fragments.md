---
title: "Return one HTML fragment for an htmx request in Chirp"
description: "Render a named template block and match it to the browser target so only the results list changes."
draft: false
weight: 20
lang: en
type: doc
tags: [fragments, htmx, blocks, page, oob]
keywords: [fragment, page, oob, htmx, block, partial, render-block, content negotiation]
category: guide
nav_title: "Fragments"
---

## What a fragment is

On a [[docs/get-started/search|search page]], the results list can change
while the form stays in place. A fragment is the HTML for that list.
The template block names what to render. The browser's `hx-target` selects
where to put it. The names can differ.

Use [Page](#page) when the same URL also serves the full page. Use `Fragment`
for a single block, `OOB` for multiple targets and `ValidationError` for form
errors with a 422 status. See [[docs/about/core-concepts/return-values|all response types]].

If clicking Back leaves just the list on screen,
[compare the three requests](#why-does-the-htmx-back-button-show-only-results).

## Fragment

Here the handler chooses explicitly between a fragment and a full page.
The list includes its own wrapper, so `outerHTML` replaces the old wrapper too.

:::{tab-set}
:::{tab-item} Handler (page.py)
```python
from chirp import Fragment, Request, Template

@app.route("/search")
def search(request: Request):
    results = do_search(request.query.get("q", ""))
    if request.is_narrow_fragment:
        return Fragment("search.html", "results_list", results=results)
    return Template("search.html", results=results)
```
:::{/tab-item}
:::{tab-item} Template (search.html)
```html
{% extends "base.html" %}

{% block content %}
  <input type="search" hx-get="/search" hx-target="#results" hx-swap="outerHTML" name="q" hx-trigger="input changed delay:250ms">

  {% block results_list %}
    <div id="results">
      {% for item in results %}
        <div class="result">{{ item.title }}</div>
      {% endfor %}
    </div>
  {% endblock %}
{% endblock %}
```
:::{/tab-item}
:::{/tab-set}

A full-page request renders everything (base layout + content + results). A narrow htmx request renders only `results_list` — the `<div id="results">` and its contents.

`Fragment(template, block, **context)` takes the template path (relative to `template_dir`), the named block to render, and keyword arguments that become the rendering context. Pass `target="dom-id"` to override the swap target for an OOB or SSE delivery.

## Detecting htmx requests

The `Request` object exposes typed properties for reacting to htmx requests. Use `is_narrow_fragment` for "should I return just the block?" — it is `True` only for a narrow fragment swap, and `False` for boosted navigations and history restores, which need full page content.

:::{warning}
`request.is_fragment` is deprecated and emits a `DeprecationWarning` on every access. It is `True` for *any* htmx request, including boosted navigations and history restores that actually need the full page — that ambiguity is the bug. Use `request.is_htmx` (any htmx request) or `request.is_narrow_fragment` (narrow swap only) instead. The old name still appears in older codebases; do not copy it forward.
:::

:::{list-table}
:header-rows: 1

* - Property
  - `True` when
* - `request.is_htmx`
  - Any htmx request (`HX-Request` header present).
* - `request.is_narrow_fragment`
  - A narrow htmx swap — excludes boosted navigations, history restores, and htmx 4 body-level `full` requests.
* - `request.htmx_target_id`
  - Normalizes `div#results`, `#results`, or legacy `results` to `results`; malformed or tag-only values return `None`.
* - `request.htmx_source_id`
  - Returns the id parsed from htmx 4 `HX-Source: tag#id`, or `None`.
* - `request.htmx_request_type`
  - Validated htmx 4 `full` / `partial` metadata, or `None`.
* - `request.is_history_restore`
  - htmx is restoring from history (cache miss on back/forward).
:::

:::{note} See also
- [[docs/build-apps/pages-navigation/request-response|request detection in detail]] — the full set of `request.htmx.*` properties.
:::

## Page

Use `Page` to let Chirp choose the response for the same template.

```python
from chirp import Page, Request

@app.route("/search")
def search(request: Request):
    results = do_search(request.query.get("q", ""))
    return Page("search.html", "results_list", results=results)
```

`Page` does not collapse to a simple "fragment or full page" boolean. It renders:

- the **full template** for normal browser navigations and htmx history restores;
- the **named fragment block** for narrow htmx requests;
- a wider **page block** for boosted navigations, when you supply one (below).

::::{dropdown} Boosted navigation: a wider fragment root
When a route is reachable by both narrow swaps and `hx-boost` navigation, the narrow block is often too small to stand alone as a page body. Pass `page_block_name` so boosted navigations get a fragment-safe root while explicit swaps still target the narrow block:

```python
return Page(
    "search.html",
    "results_list",
    page_block_name="page_root",
    results=results,
)
```

- `results_list` stays the narrow fragment target for explicit swaps.
- `page_root` becomes the fragment-safe root for boosted navigation.

For mounted page-directory templates that follow Chirp's conventional `page_root` / `page_content` blocks, `Page.mounted("dashboard/page.html", **ctx)` wires both names for you.
::::{/dropdown}

### Why does the htmx Back button show only results?

You open `/search`, filter the list, follow a result and press Back.
The rows reappear but the search form is gone. First find out whether
the browser requested a page or restored a saved snapshot.

```text
Back
 ├─ No request  → inspect the saved history snapshot
 └─ GET /search → inspect the response body
                  ├─ form and rows → inspect the history target
                  └─ rows only     → check the cache and the handler
```

On a [history cache miss](https://htmx.org/docs/#history), htmx needs
enough HTML to reconstruct the page. A handler that returns a fragment
whenever it sees `HX-Request` can mistake a restore for a list update.
Use [Page](#page) above, with the form outside the `results_list` block.
For a manual branch, check `request.is_narrow_fragment` before returning
only the rows.

In a test using Chirp’s `TestClient`, compare the same URL three ways.
This assumes your search template has one form outside the block.

```python
from chirp.testing import TestClient

async def test_search_history():
    async with TestClient(app) as client:
        visit = await client.get("/search")
        swap = await client.fragment("/search", target="results")
        back = await client.fragment("/search", history_restore=True)
        assert "<form" in visit.text
        assert "<form" not in swap.text
        assert "<form" in back.text
```

If these checks pass but the deployed site still loses the form, compare
the origin and cached responses in the Network panel. Look for
`HX-History-Restore-Request: true` on the restore. The exact request
headers depend on your htmx version and settings. If the cache treats the
restore and the narrow swap as identical, bypass shared caching for this
route while you [compare the response variants](https://lbliii.github.io/lbliii/htmx-cache-debugger/).

### Can one route handle both filtering and Back?

Here is the tempting shortcut. Whenever `HX-Request` is true, send only
the list. It works until the browser needs the whole search screen again
and sends that same header on a history restore.

With Chirp, name the part that changes once. The fruit search in the
download returns this page.

```python
from chirp import Page

def search_page(matches, query):
    return Page("search.html", "results", items=matches, query=query)
```

Keep the form outside the `results` block. Now follow a search for
`ap` through three requests to the same address.

| Request | Branch on HX-Request alone | Chirp Page |
|---|---|---|
| Open the page | Form and matches | Form and matches |
| Filter the list | Matches only | Matches only |
| Restore with both htmx headers | Matches only | Form and matches |

[Switch between filtering and Back](https://lbliii.github.io/lbliii/htmx-cache-debugger/#compare)
and run the fruit search locally. Look for `apricot` in every response
and the form in just the first and last. A hand-written handler can do
the same by checking the restore header too. `Page` keeps that decision
in one place across routes. A proxy that serves an old response can still
bypass the handler entirely.

## OOB (out-of-band swaps)

Sometimes one action updates several parts of the page. `OOB` sends a primary fragment plus additional out-of-band fragments in a single response.

```python
from chirp import OOB, Fragment, Request

@app.route("/cart/add", methods=["POST"])
async def add_to_cart(request: Request):
    item = await add_item(request)
    return OOB(
        Fragment("cart.html", "cart_items", items=get_cart()),
        Fragment("layout.html", "cart_count", count=cart_count()),
        Fragment("layout.html", "total_price", total=cart_total()),
    )
```

The first fragment is the primary swap target. Each additional fragment is rendered with `hx-swap-oob="true"` and an `id` matching its target (the block name by default, or `Fragment(..., target="id")`), so htmx swaps them into the right places.

:::{warning}
OOB region updates must resolve to a block that exists in the target template, or Chirp raises `BlockNotFoundError` rather than emitting an empty swap that silently wipes live DOM content. `app.check()` enforces this at startup. See [[docs/quality/contracts-debugging/oob-registry|the OOB region registry]] for registering and validating shell regions.
:::

## ValidationError

`ValidationError` bundles the common htmx form pattern: validate server-side, re-render the form fragment with errors, and return a **422** status so htmx knows to swap the error content.

```python
from chirp import ValidationError, Request
from chirp.validation import validate, required, email

RULES = {"email": [required, email]}

@app.route("/register", methods=["POST"])
async def register(request: Request):
    form = await request.form()
    result = validate(form, RULES)
    if not result:
        return ValidationError(
            "register.html", "form_errors",
            errors=result.errors, form=form,
        )
    # ... create the user
```

The `form_errors` block re-renders with a 422 status. Chirp's managed htmx 4 bundle
swaps 4xx HTML by policy, so use the form's ordinary local `hx-target`. Pass
`retarget="#error-banner"` to add an `HX-Retarget` header when errors should
land in a different element than the trigger. Htmx 2 applications retain their
configured response-handling behavior.

:::{note} See also
- [[docs/build-apps/forms-data/forms-validation|Forms & validation]] — the full `validate()` API, validator functions, and form patterns.
:::

## Where fragments come from

Chirp discovers block names, regions, and dependencies from the template at build time — it never hard-codes which blocks exist. That is what backs fragment validation in `app.check()` and automatic OOB region discovery. You render blocks; you do not register them.

::::{dropdown} How Chirp finds blocks
Chirp uses Kida's `template_metadata()` to introspect each template's AST at build time. Block names, regions, and dependencies come from the AST, which enables:

- **Validation** — `Fragment`/`Page` block names are checked before render.
- **OOB discovery** — blocks named `*_oob` are discovered automatically for app shells.
- **Layout contracts** — each block's `depends_on` and `cache_scope` drive when OOB regions re-render.

This is build-time machinery you do not call directly. See [[docs/build-apps/html-fragments/kida-integration|Kida integration]] for the full flow.
::::{/dropdown}

:::{note} See also
Fragments live inside layouts and reusable blocks — those topics have their own homes:

- [[docs/build-apps/html-fragments/layout-patterns|Layout patterns]] — block inheritance, boosted-root layouts, extension blocks, and shell OOB regions.
- [[docs/build-apps/html-fragments/fragment-blocks|Fragment blocks]] — the `{% fragment %}` block directive.
- [[docs/build-apps/html-fragments/kida-integration|Kida integration]] — how Chirp reads templates and maps shell regions to DOM ids.
:::

## Next step

Push fragments to the browser in real time with [[docs/build-apps/streaming-updates/server-sent-events|Server-Sent Events]] — the same named blocks, streamed instead of swapped on request.

:::{related}
:::
