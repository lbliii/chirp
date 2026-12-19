# [![Chirp — Python web framework](https://raw.githubusercontent.com/lbliii/chirp/main/site/brand/assets/readme.webp)](https://lbliii.github.io/chirp/)

[![PyPI version](https://img.shields.io/pypi/v/bengal-chirp.svg)](https://pypi.org/project/bengal-chirp/)
[![Python 3.14+](https://img.shields.io/badge/python-3.14+-blue.svg)](https://pypi.org/project/bengal-chirp/)
[![Status: Alpha](https://img.shields.io/badge/status-alpha-orange.svg)](https://pypi.org/project/bengal-chirp/)

**One route and one template for a page and its live updates.**

Chirp is a hypermedia-native Python framework for server-rendered product UIs.
Open a search link and you get the whole page. Type in the search box and
only the results change. Both responses use the same [Kida](https://github.com/lbliii/kida)
template, so there’s one place to change how a result looks.

The route returns `Page("search.html", "results", items=matches, query=query)`.
That tells Chirp which block to render on an update. Run `chirp check` to
catch a missing template block or a broken htmx target before you deploy.

[Furatena](https://github.com/lbliii/furatena/blob/main/src/furatena/catalog/docs_app.py)
uses Chirp to serve documentation and search routes.
[Plume](https://github.com/lbliii/plume/blob/master/src/plume/chirp_plugin.py)
uses Chirp to serve interactive pages and check that forms have matching handlers.

[Documentation](https://lbliii.github.io/chirp/) · [Examples](examples/README.md) · [Compare frameworks](#when-to-choose-chirp) · [Architecture](docs/architecture-guide.md)

## Build a live search

Install Chirp on Python 3.14 or later and make a directory for your template.

```bash
pip install bengal-chirp
mkdir templates
```

Save this as `app.py`.

```python
from pathlib import Path

from chirp import App, AppConfig, Page, Request

app = App(config=AppConfig(template_dir=Path(__file__).parent / "templates"))
fruit = ("apple", "apricot", "pear")

@app.route("/search")
def search(request: Request):
    query = request.query.get("q", "")
    matches = [item for item in fruit if query.casefold() in item]
    return Page("search.html", "results", items=matches, query=query)

if __name__ == "__main__":
    app.run()
```

In `templates/search.html`, wrap the list in a block called `results`.

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Fruit search</title>
  <script defer src="https://cdn.jsdelivr.net/npm/htmx.org@2.0.10/dist/htmx.min.js"></script>
</head>
<body><main>
  <form method="get" action="/search" hx-get="/search"
        hx-trigger="submit, input changed delay:250ms" hx-target="#results"
        hx-swap="outerHTML">
    <label>Fruit <input name="q" type="search" value="{{ query }}"></label>
    <button>Find</button>
  </form>
  {% block results %}
  <ul id="results" hx-disinherit="*" aria-live="polite">
    {% for item in items %}<li>{{ item }}</li>{% else %}<li>No matches</li>{% end %}
  </ul>
  {% endblock %}
</main></body>
</html>
```

Run `python app.py` and visit `http://127.0.0.1:8000/search`. Type **ap**.
Apple and apricot remain. The input keeps focus because only the list changes.

### See what crossed the wire

Run these in a second terminal. Both ask for the same URL.

```bash
curl 'http://127.0.0.1:8000/search?q=ap'
curl -H 'HX-Request: true' -H 'HX-Target: results' \
  'http://127.0.0.1:8000/search?q=ap'
```

The first response includes the form. The second starts with `<ul id="results"`.
`Page` names the template block that Chirp renders. The form’s `hx-target` points
to the element that htmx replaces. With JavaScript off, the same form submits
a regular GET and returns the full page.

### Catch a broken target

Change `hx-target="#results"` to `hx-target="#missing"` in the form.
From the directory containing `app.py`, run the checker.

```bash
PYTHONPATH=. chirp check app:app
```

The checker warns that the page has no element with the ID `missing`.
Restore `#results` and run it again. The block name tells Chirp what to
render. The element ID tells htmx where to put it.

[Walk through the search example](https://lbliii.github.io/chirp/docs/get-started/search/) · [Build a form](https://lbliii.github.io/chirp/docs/get-started/first-fragment-app/)

## When to choose Chirp

Chirp fits search pages, editable tables and live dashboards where Python
already has the data and the browser needs the next piece of HTML.

| If you’re considering… | Choose it for… | Choose Chirp when… |
| --- | --- | --- |
| Flask | A small WSGI app with existing Jinja templates and extensions | You want the framework to check the links between routes, template blocks and htmx targets. |
| Django | A product built around Django’s ORM and admin | The main work is composing a server-rendered UI from pages, fragments and streams. |
| FastAPI | A JSON API with OpenAPI clients | Your clients are browsers that can use rendered HTML directly. |

[Compare other approaches](https://lbliii.github.io/chirp/docs/about/comparison/) · [Non-goals](https://lbliii.github.io/chirp/docs/about/non-goals/)

## Choose a response

| What the browser needs | What to return |
| --- | --- |
| A complete article | `Template` |
| A search page on navigation and just the results while typing | `Page` |
| A replacement row after an edit | `Fragment` |
| A dashboard shell while slower panels load | `Stream` or `Suspense` |
| Progress updates after a job starts | `EventStream` |

See [typed returns](https://lbliii.github.io/chirp/docs/about/core-concepts/return-values/)
for examples. JSON and explicit `Response` objects are also available.

## Start a project

For an app with forms, sessions and authentication, install the extras and
generate a starter project. You own the templates, CSS and scripts.

```bash
pip install 'bengal-chirp[sessions,forms,auth]'
chirp new myapp
cd myapp
chirp check app:app
python app.py
```

Use `chirp new myapp --shell` for persistent navigation or `chirp new myapp --desktop`
for a native window. See [migration](docs/ui-migration.md) for existing apps.

| During development | Command |
| --- | --- |
| Run with Chirp DevTools | `chirp dev app:app` |
| List routes | `chirp routes app:app` |
| Check routes, template blocks and fragment targets | `chirp check app:app --coverage` |
| Inspect versions and components | `chirp inspect app:app --agent-context --json` |

[Chirp Verify](plugins/chirp-verify/) adds an opt-in contract check for Claude Code and Codex.

Chirp serves a live ASGI application. For compatible routes, `chirp freeze`
can also produce a static site. Read the
[compiler guide](docs/hypermedia-application-compiler.md) to see how the route,
template block and target fit together.

## Build an application

- [Full-Application Journey](https://lbliii.github.io/chirp/docs/tutorials/full-application-journey/) walks through database writes, validation, navigation, server-sent events and diagnostics.
- [Build Apps](https://lbliii.github.io/chirp/docs/build-apps/) covers forms, sessions, authentication and data access with Shapes.
- [Quality & Operations](https://lbliii.github.io/chirp/docs/quality/) covers testing, debugging and deployment.

### Try a working app

Choose a ready-to-run example on Railway.
[Forum](https://railway.com/deploy/chirp-forum?referralCode=KU30ob&utm_medium=integration&utm_source=template&utm_campaign=generic),
[Feedback Board](https://railway.com/deploy/chirp-feedback-board?referralCode=KU30ob&utm_medium=integration&utm_source=template&utm_campaign=generic),
[Changelog](https://railway.com/deploy/chirp-changelog?referralCode=KU30ob&utm_medium=integration&utm_source=template&utm_campaign=generic),
[Launch Board](https://railway.com/deploy/chirp-launch-board?referralCode=KU30ob&utm_medium=integration&utm_source=template&utm_campaign=generic),
or [Hookbox](https://railway.com/deploy/chirp-hookbox?referralCode=KU30ob&utm_medium=integration&utm_source=template&utm_campaign=generic).

## Production and deployment

For multi-tenant apps, the [production profile](site/content/docs/quality/deployment/production-profile.md)
combines signed sessions, authentication, CSRF, tenant authorization and
database lifecycle in one opt-in configuration. Mounted routes inherit the
root policy. Allow guest readers on selected routes or serve stateless
documentation with tenant checks and no session cookie. Existing `App()`
applications keep their current behavior.

Chirp apps run on [Pounce](https://github.com/lbliii/pounce), an ASGI server with
HTTP/2, graceful shutdown, Prometheus metrics, rate limiting, and multi-worker
scaling. From the starter project directory, validate both layers before deployment.

```bash
chirp check app:app --warnings-as-errors
pounce check --app app:app
```

Follow the [production deployment guide](https://lbliii.github.io/chirp/docs/quality/deployment/production/)
for deployment posture and caveats. Framework-owned paths have free-threading
coverage under Python 3.14t. Application globals and optional integrations need
their own synchronization proof.

For performance comparisons, see the [committed baseline](benchmarks/README.md#committed-network-baseline).
These synthetic benchmarks describe the measured environment. Check the
[claims ledger](docs/design/public-claims.json) for supporting evidence.

### Run the same app on macOS

To open the same HTTP app in a macOS window, install the
`chirp-perch` distribution from `desktop/` and run `perch`. `chirp desktop`
runs the same commands.
The supported build is free-threaded Python 3.14 on macOS. Windows bundles,
Linux bundles, and auto-update are not supported. See the
[desktop guide](https://lbliii.github.io/chirp/docs/quality/deployment/desktop/).

### Experimental HTTP QUERY

Chirp supports RFC 10008 `QUERY` on explicit ASGI routes for controlled
early-adopter use. Use it only when a read-only query is too large or structured
for a practical URI. Bookmarkable searches and native HTML forms work best with GET.
The route declares accepted media types while the handler keeps Chirp's normal
typed HTML returns and one-template/named-block render surface.
Keep a GET fallback and verify the exact deployment path. Browser, Pounce,
Uvicorn, and Nginx proof exists, but stable promotion and universal proxy/CDN support are **not** claimed.

See the [HTTP QUERY adoption guide](https://lbliii.github.io/chirp/docs/build-apps/pages-navigation/http-query/)
for compatibility evidence and release gates.

## Project status

Chirp is **alpha**. APIs and scaffolds can change. Check the
[public API](docs/public-api.md), [reference](https://lbliii.github.io/chirp/docs/reference/)
and [changelog](CHANGELOG.md) before upgrading.

## License

MIT
