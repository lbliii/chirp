---
title: App Shells
description: Persistent layout with SPA-style navigation and fragment regions
draft: false
weight: 35
lang: en
type: doc
tags: [app-shell, htmx, navigation, layout]
keywords: [app-shell, sidebar, navigation, fragment, page, boost, htmx]
category: guide
---

A shell keeps the navigation and page frame in place while a request updates the main content. Start with `chirp new project --shell` and open `pages/_layout.html`. The generated app owns its theme, forms and navigation.

## Build a shell

The outer layout declares both the full-document target and the outlet for a boosted navigation. Here the page context supplies `items_url`.

```html
{# target: body #}
{# outlet: main #}
{% extends "chirp/layouts/shell.html" %}
{% block shell %}
<nav aria-label="Main" hx-boost="true" hx-target="#main" hx-select="#page-content">
  <a href="/">Home</a>
  <a href="{{ items_url }}">Items</a>
</nav>
<main id="main"><div id="page-content">{% block content %}{% end %}</div></main>
{% end %}
```

Follow a link with JavaScript disabled first. It must return a document. Enable boosting and check that the response includes the selected `#page-content` wrapper and that only one `#main` remains.

## Active state

Use `current_path` for the active link. Set `aria-current="page"` on the matching link and omit it on other links. If navigation lives outside the outlet, update its active state through an out-of-band swap.

## OOB regions

Use a Kida region for markup shared between the initial page and a later out-of-band response. Register the region against the same DOM id that the full document renders.

```python
app.register_oob_region("breadcrumbs_oob", target_id="breadcrumbs")
```

```html
<nav id="breadcrumbs" aria-label="Breadcrumb">
  {% region breadcrumbs_oob(page_title="Home") %}
    <span aria-current="page">{{ page_title }}</span>
  {% end %}
</nav>
```

Keep the wrapper outside the swapped outlet. See [[docs/quality/contracts-debugging/oob-registry|OOB registry]] for the block and target rules.

## Forms inside the shell

Forms with an explicit `hx-target` override the inherited shell attributes
naturally — no defensive wrappers needed:

```html
<form hx-post="/contacts/create"
      hx-target="#contacts-list"
      hx-swap="outerHTML">
  <input name="name" required>
  <button type="submit">Add</button>
</form>
```

Use `fragment_island` or `hx-disinherit` only when a region needs to fully opt
out of the inherited boost/target/swap/select chain.

To re-render a form block on a validation failure, return
[[docs/build-apps/forms-data/forms-validation|`ValidationError`]] with the form
block name and a 422 status:

```python
async def post(request: Request):
    form = await request.form()
    result = validate(form, rules)
    if not result:
        return ValidationError(
            "contacts/page.html",
            "contact_form",
            retarget="#contact-form-card",
            errors=result.errors,
            form=form,
        )
    # ... success path
```

## Shell actions

Routes contribute actions to the topbar (buttons, links, menus) by returning a
`context()` dict with a `shell_actions` key from a `_context.py` file — not a
standalone `shell_actions()` function.

```python
# pages/contacts/_context.py
from chirp import ShellAction, ShellActions, ShellActionZone

def context() -> dict:
    return {
        "shell_actions": ShellActions(
            primary=ShellActionZone(
                items=(ShellAction(id="add", label="Add Contact", icon="add", href="/contacts/new"),),
            ),
        ),
    }
```

There are three zones:

- **primary** — main buttons/links (e.g. "New project", "Deploy").
- **controls** — secondary actions (e.g. "Metrics", filters).
- **overflow** — dropdown menu (e.g. "More" with Archive, Export, Docs).


Chirp renders the built-in controls through `chirp/shell_actions.html`. Style `[data-chirp-shell-actions]`, `[data-chirp-shell-zone]` and `[data-chirp-shell-kind]` in your stylesheet. A custom renderer must preserve the `chirp-shell-actions` target and the form's CSRF field.

## Route contract and sections

Read `tab_items` and `breadcrumb_items` in your template. A route joins a section through `RouteMeta.section`. See [[docs/quality/contracts-debugging/route-contract|Route contract]].

## Debugging a shell

Run `chirp check app:app`. In debug mode, press `Ctrl+Shift+D` to compare normal, boosted and targeted requests. Check the selected wrapper, OOB ids, and form targets. Verify the title and keyboard focus after navigation.

For a pre-existing ChirpUI integration see [[docs/build-apps/ui-extensions/chirp-ui|Migrate from ChirpUI to Plume]].
