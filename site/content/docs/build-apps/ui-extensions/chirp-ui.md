---
title: Migrate from ChirpUI
description: Move a ChirpUI screen to Plume components, or to application-owned HTML, Kida and CSS
draft: false
weight: 25
lang: en
type: doc
tags: [guides, templates, migration]
keywords: [shell, templates, CSS, forms, plume]
category: guide
---

ChirpUI is deprecated and [archived](https://github.com/lbliii/chirp-ui). [Plume](https://github.com/lbliii/plume) is the replacement. Plume does not ship a rigid component library. A page breaks down into components naturally: `{% def %}` blocks with typed parameters and `{% slot %}`, kept in a `_components/` folder.

Existing ChirpUI releases remain available. Keep your previous lockfile until the screens below work with Plume, or with templates your application owns.

## Move one screen at a time with Plume

1. Install `plume-pages`. Read the [Plume format](https://github.com/lbliii/plume/blob/master/SPEC.md), [shared components](https://github.com/lbliii/plume/blob/master/docs/design/shared-components.md) and [Chirp hosting](https://lbliii.github.io/plume/docs/hosting/).
2. Put shared markup in `_components/` at the route-tree root. The folder is flat. A component file is a normal `.plume` file whose stem matches one of its `{% def %}` names. `card.plume` must define `card`. Call a component by name. There is no import.
3. Put the shell in `_layout.plume`. Each layout wraps its subtree through one `content` block and may declare a `nav` block. Nested folders can add another `_layout.plume`. See the [gallery](https://github.com/lbliii/plume/tree/master/examples/routes/gallery) for a working catalog.
4. Mount the tree in Chirp with `PlumeRoutes`, or mount individual `.plume` files with `PlumePlugin`. Enable htmx on the app when you mount a route tree.
5. Keep field names, labels, error descriptions, CSRF fields, form methods and submit URLs while you replace each `chirpui/` import. Put `method="post"` and the matching `action` on the form so a browser can submit it without JavaScript.
6. Move colors, spacing, themes and behavior into your static assets. Update selectors that expected a `chirpui-` prefix.
7. Remove `use_chirp_ui(app)`, imports from `chirp.ext.chirp_ui`, `--with-chirpui` and the `with_chirpui` handler argument. Remove the `ui` extra and `chirp-ui` dependency from your project, refresh the lockfile and test a clean install. Keep any other extras the application uses.

A shared card looks like this. Call it as `{{ card(title="Hi") }}` or `{% call card(title="Hi") %}body{% end %}`. Plume checks required arguments and compares types when it can determine both sides of the call.

```
@plume 1
title = "Card"

@layout
{% def card(title: str, tone: str = "calm") %}
<section class="card {{ tone }}"><h3>{{ title }}</h3>{% slot %}</section>
{% end %}
```

Mount a route tree or a folder of individual pages:

```python
from chirp import App, AppConfig
from plume.chirp_plugin import PlumePlugin, PlumeRoutes

app = App(AppConfig(htmx=True))
app.mount("/", PlumeRoutes("store"))   # nested pages, _layout.plume, _components/
# app.mount("/", PlumePlugin("pages"))  # individual .plume files
```

`PlumePlugin` registers a GET for every page that sets `route` in its `@plume` header. A file named `tasks.plume` becomes `tasks.plume.html` in Chirp's template loader. For custom input or fragment negotiation, a Chirp handler can return `Template` or `Page` using `page.context(inputs)`.

## Map common `chirpui/*` macros

Plume does not ship these macros. Write the markup your screen needs as a `{% def %}` in `_components/`, or as HTML in the page or `_layout.plume`.

| ChirpUI macro | Plume approach |
| --- | --- |
| `chirpui/surface.html` (`card`, panels) | A `_components/` definition with typed params and `{% slot %}` for the body. The [gallery card](https://github.com/lbliii/plume/blob/master/examples/routes/gallery/_components/card.plume) is the working pattern. |
| `chirpui/layout.html` (`container`, `stack`, `grid`, `app_shell`) | `_layout.plume` for the shell. Layout helpers become components or ordinary HTML and CSS in the page. |
| `chirpui/badge.html` | `_components/badge.plume` with a typed `label` or `tone` parameter. |
| `chirpui/drawer.html` | A component with `{% slot %}` for the panel body. Open and close it with an `@interactions` click or an `@islands` control. |
| `chirpui/tooltip.html` | A component that wraps the trigger and the hint text in `{% slot %}`. |
| `chirpui/breadcrumbs.html` | A `_components/` definition, or a `nav` block on `_layout.plume`. |

## App-owned Kida components

Keep Chirp handlers and `.html` templates when that is the better fit for the screen. Replace imports from `chirpui/` with local Kida components or ordinary HTML. Keep field names, labels, error descriptions, CSRF fields, form methods and submit URLs. [Migrate a field](https://github.com/lbliii/chirp-ui/blob/1493ed8af7df88878d2a31cf1efce3ced3c37a74/site/content/docs/get-started/app-owned-field.md).

Generate a comparison app in a separate directory with `chirp new reference --shell`. For a form-based project use `chirp new reference`. Compare the layout, static directory and middleware with your project. Do not generate over your application.

The `bem("alert", "success")` filter emits `alert alert--success`. Listen for `chirp:tab-changed` and use `.copy-btn` for delegated copy controls.

Declare `{# outlet: main #}` explicitly in the root layout. Keep a single `#main` around `#page-content`. Use `chirp/layouts/shell.html` and `chirp/macros/shell_actions.html` or register an application renderer. Keep `#chirp-shell-actions` for OOB updates. Use `chirp-document-title` for title swaps. Register custom page shell contracts, layout presets and OOB targets explicitly.

## Check the browser and the response headers

Chirp no longer supplies the adapter's static mount, component loaders, runtime probes or package-specific CSS and CSP checks. Enable Alpine explicitly only if needed, register any application stores and keep the session, CSRF and security middleware. Check nonce propagation and browser CSP errors before removing old script tags. Avoid relaxing the policy to repair missing assets.

Run `chirp check app:app`. For a Plume tree, also run `plume check` on the pages folder. Load each route directly, follow a boosted link and navigate back. Verify a plain form submission with JavaScript disabled, a rejected missing token, a validation error, keyboard focus, title updates and shell action replacement. Compare the result with a clean install that has no optional UI package.

[Retired examples at their last source revision](https://github.com/lbliii/chirp/tree/5f6b934128fd359867d5d0f6fcc10917bc469ef6/examples/chirpui) are available for reference. For current Chirp examples see [Contacts](https://github.com/lbliii/chirp/tree/main/examples/standalone/contacts) and [Kanban](https://github.com/lbliii/chirp/tree/main/examples/standalone/kanban). For a Plume catalog see the [gallery](https://github.com/lbliii/plume/tree/master/examples/routes/gallery).
