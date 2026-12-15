---
title: Migrate from ChirpUI
description: Move a shell or form to application-owned HTML, Kida and CSS
draft: false
weight: 25
lang: en
type: doc
tags: [guides, templates, migration]
keywords: [shell, templates, CSS, forms]
category: guide
---

ChirpUI is deprecated. Existing releases remain available. Keep your previous lockfile until the screens below work with your own templates.

## Move one screen at a time

1. Generate a comparison app in a separate directory with `chirp new reference --shell`. For a form-based project use `chirp new reference`. Compare the layout, static directory and middleware with your project. Do not generate over your application.
2. Replace imports from `chirpui/` with local Kida components or ordinary HTML. Keep field names, labels, error descriptions, CSRF fields, form methods and submit URLs. [Migrate a field](https://github.com/lbliii/chirp-ui/blob/1493ed8af7df88878d2a31cf1efce3ced3c37a74/site/content/docs/get-started/app-owned-field.md).
3. Move colors, spacing, themes and behavior into your static assets. The `bem("alert", "success")` filter emits `alert alert--success`. Update selectors that expected a `chirpui-` prefix. Listen for `chirp:tab-changed` and use `.copy-btn` for delegated copy controls.
4. Declare `{# outlet: main #}` explicitly in the root layout. Keep a single `#main` around `#page-content`. Use `chirp/layouts/shell.html` and `chirp/macros/shell_actions.html` or register an application renderer. Keep `#chirp-shell-actions` for OOB updates. Use `chirp-document-title` for title swaps. Register custom page shell contracts, layout presets and OOB targets explicitly.
5. Remove `use_chirp_ui(app)`, imports from `chirp.ext.chirp_ui`, `--with-chirpui` and the `with_chirpui` handler argument. Remove the `ui` extra and `chirp-ui` dependency from your project, refresh the lockfile and test a clean install. Keep any other extras the application uses.

## Check the browser and the response headers

Chirp no longer supplies the adapter's static mount, component loaders, runtime probes or package-specific CSS and CSP checks. Enable Alpine explicitly only if needed, register any application stores and keep the session, CSRF and security middleware. Check nonce propagation and browser CSP errors before removing old script tags. Avoid relaxing the policy to repair missing assets.

Run `chirp check app:app`. Load each route directly, follow a boosted link and navigate back. Verify a plain form submission with JavaScript disabled, a rejected missing token, a validation error, keyboard focus, title updates and shell action replacement. Compare the result with a clean install that has no optional UI package.

[Retired examples at their last source revision](https://github.com/lbliii/chirp/tree/5f6b934128fd359867d5d0f6fcc10917bc469ef6/examples/chirpui) are available for reference. For current examples see [Contacts](https://github.com/lbliii/chirp/tree/main/examples/standalone/contacts) and [Kanban](https://github.com/lbliii/chirp/tree/main/examples/standalone/kanban).
