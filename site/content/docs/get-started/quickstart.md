---
title: Quickstart with login
description: Generate a project with a login form, sessions and a dashboard.
draft: false
weight: 20
lang: en
type: doc
tags: [quickstart, tutorial]
keywords: [quickstart, hello world, first app, templates, fragments]
category: onboarding
---

## What you'll build

For a first look at Chirp, [[docs/get-started/search|run the two-file search page]].
This quickstart creates a larger project with login, sessions and a dashboard.

## Start a project

Use a [[docs/get-started/installation|Python 3.14 virtual environment]].
The generated app needs the sessions, forms and auth extras.

```bash
python -m pip install "bengal-chirp[sessions,forms,auth]"
chirp new myapp
cd myapp
python app.py
```

Open [the dashboard](http://127.0.0.1:8000/dashboard) and sign in locally with
`admin` and `password`. Replace the demo user before sharing the app.

`app.py` installs middleware for sessions, authentication, CSRF protection and
security headers. In Chirp 0.15.2, `chirp check` flags the starter layout’s boosted links,
optional actions block and missing outlet declaration. Review these
[[docs/quality/contracts-debugging|diagnostics]] before using strict CI checks.

Look in `models.py` for the user, `pages/` for routes,
`static/` for styles and `tests/` for the login tests.
[[docs/get-started/project-layout|Explore the generated files]].

For a smaller project, run `chirp new small --minimal` in a separate directory.
It keeps sessions, CSRF protection and security headers, with a single route
and `templates/index.html`.

Both projects read `CHIRP_SECRET_KEY` and refuse to run in production with the
placeholder. Generate a secret once and store it in your deployment environment.

```bash
export CHIRP_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
```

See [[docs/quality/deployment/auth-hardening|auth hardening]] and
[[docs/quality/deployment/production|production settings]] before deploying.

## Add a template

Edit `pages/dashboard/page.html`, save and reload the dashboard.
The parent layout in `pages/_layout.html` holds the shared navigation.
For a hand-written route, return `Template("index.html", title="Home")`
to render a [[docs/build-apps/html-fragments/kida-integration|Kida template]] in full.

## Render a fragment

If a filter changes one list on the dashboard, wrap that list in a named
block. [[docs/get-started/search|The search route]] returns `Page` so a link
opens the page and typing fetches the list. Use `Fragment` for a route that
always sends the block. See [[docs/build-apps/html-fragments/fragments|how boosted navigation and history restores work]].

## Wire up htmx

The starter sets `htmx=True`. Chirp adds the script to the page.
Use `hx-get` for the request URL and `hx-target` for the element to update.
When the response includes that element, `hx-swap="outerHTML"` replaces it.

## Stream live updates

If someone else can change the list, [[docs/build-apps/streaming-updates/server-sent-events|send events]]
after the page loads. Mark dynamically referenced stream routes `referenced=True` so the checker can recognize them. Pass a called async generator to `EventStream(stream())`.
The [[docs/examples/sse|live feed example]] includes the browser connection.

## Next steps

[[docs/get-started/first-fragment-app|Test a form submission]] · [[docs/about/core-concepts/return-values|Choose a response]] · [[docs/tutorials/view-transitions-oob|Update several regions]]
