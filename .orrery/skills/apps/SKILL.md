---
name: chirp-apps
description: Build and run Chirp hypermedia apps with typed HTML returns, htmx fragments, and the chirp CLI. Use when scaffolding a Chirp project, writing routes that return Page or Fragment, adding live search or forms, or validating an app with chirp check.
---

# Chirp apps

Chirp is a Python web framework for server-rendered HTML. One route can return a full page for navigation and a named template block for an htmx swap. Import from `chirp`. The PyPI package is `bengal-chirp`. Python 3.14 or later is required.

Read [reference.md](reference.md) for signatures. Prefer the public docs when a detail is missing here.

## Install

```bash
python -m pip install bengal-chirp
python -c "import chirp; print(chirp.__version__)"
```

Optional extras use the same distribution name: `bengal-chirp[forms]`, `bengal-chirp[sessions]`, `bengal-chirp[auth]`, `bengal-chirp[testing]`, `bengal-chirp[ai]`. A starter with forms, sessions, and auth:

```bash
python -m pip install 'bengal-chirp[sessions,forms,auth]'
chirp new myapp
cd myapp
PYTHONPATH=. chirp check app:app
python app.py
```

`chirp new myapp --minimal` writes `app.py` and `templates/index.html`. Other flags: `--shell`, `--sse`, `--stream`, `--ai`, `--skill`, `--desktop`.

## Core API

```python
from chirp import App, AppConfig, Page, Request

app = App(config=AppConfig(htmx=True, workers=1))

@app.route("/search")
def search(request: Request):
    query = request.query.get("q", "")
    return Page("search.html", "results", query=query)

if __name__ == "__main__":
    app.run()
```

Verified signatures:

- `App(config=None, *, db=None, migrations=None, settings=None, kida_env=None)`
- `app.route(path, *, methods=None, name=None, referenced=False, template=None, inline=False, query_media_types=None)`
- `app.run(host=None, port=None)`
- `app.check(*, warnings_as_errors=False, coverage=False, deploy=False, profile=None, all_owners=False)`
- `AppConfig(debug=False, host="127.0.0.1", port=8000, htmx=False, template_dir="templates", workers=0, ...)`
- `AppConfig.from_env(prefix="CHIRP_", **overrides)`
- `Page(template_name, block_name, *, page_block_name=None, **context)` — `block_name` is required
- `Template(template_name, /, **context)`
- `Fragment(template_name, block_name, /, *, target=None, swap=None, **context)`
- `request.query.get("q", "")`, `await request.form()`, `request.is_htmx`

Return types drive the response. `Page` renders the full template for a normal GET and the named block for a narrow htmx request. Use `Template` for a full document with no fragment negotiation. Use `Fragment` when the client always wants one block. Use `OOB(main, *fragments)` to swap extra targets. Use `ValidationError(template, block, **context)` for a 422 form re-render. Use `MutationResult(redirect, *fragments)` after a write. Use `EventStream(generator)` for SSE after the page has loaded. Use `Suspense(template, *, defer_map=None, defer_blocks=None, error_block=None, **context)` when the shell should paint before slow data.

Handlers may be sync or async. Path params are `{name}` in the route and arguments on the handler. A `dict` return is JSON. A `str` return is HTML. `Response("Created").with_status(201).with_header("X-Custom", "chirp")` is the explicit response type.

Enable managed htmx with `AppConfig(htmx=True)`. Default `htmx_version` is `"4.0.2"`. Keep a no-JS fallback: a GET form still works when htmx does not load.

## CLI

Commands that load an app take `module:attr`, for example `app:app`. From the project directory:

```bash
chirp dev app:app
chirp run app:app
chirp routes app:app
chirp check app:app --coverage
chirp check app:app --warnings-as-errors
chirp inspect app:app --agent-context --json
```

`chirp check` flags: `--warnings-as-errors`, `--coverage`, `--deploy`, `--json`, `--baseline PATH`, `--include-info`, `--all-owners`, `--profile NAME` (`desktop` reports external script URLs). `chirp dev` and `chirp run` accept `--host`, `--port`, `--production`, `--workers`, `--metrics`, `--rate-limit`, `--queue`, `--sentry-dsn`. `chirp freeze app:app outdir` writes static HTML. If the package is not installed editable, set `PYTHONPATH=.`.

## Examples

### Hello

```python
from chirp import App, Request, Response

app = App()

@app.route("/")
def index():
    return "Hello, World!"

@app.route("/greet/{name}")
def greet(name: str):
    return f"Hello, {name}!"

@app.route("/api/status")
def status():
    return {"status": "ok"}

@app.route("/custom")
def custom():
    return Response("Created").with_status(201).with_header("X-Custom", "chirp")

@app.error(404)
def not_found(request: Request):
    return f"Nothing at {request.path}"

if __name__ == "__main__":
    app.run()
```

### Live search

`app.py`:

```python
from chirp import App, AppConfig, Page, Request

app = App(config=AppConfig(htmx=True, workers=1))
fruit = ("apple", "apricot", "pear")

@app.route("/search")
def search(request: Request):
    query = request.query.get("q", "")
    matches = [item for item in fruit if query.casefold() in item]
    return Page("search.html", "results", items=matches, query=query)

if __name__ == "__main__":
    app.run()
```

`templates/search.html`:

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Fruit search</title>
</head>
<body><main>
  <form method="get" action="/search" hx-get="/search"
        hx-trigger="submit, input changed delay:250ms" hx-target="#results"
        hx-swap="outerHTML">
    <label>Fruit <input name="q" type="search" value="{{ query }}"></label>
    <button>Find</button>
  </form>
  {% block results %}
  <ul id="results" aria-live="polite">
    {% for item in items %}<li>{{ item }}</li>{% else %}<li>No matches</li>{% end %}
  </ul>
  {% endblock %}
</main></body>
</html>
```

A normal GET returns the full page. `HX-Request: true` plus `HX-Target: results` returns the `#results` block. After edits, run `PYTHONPATH=. chirp check app:app`.

### Test with TestClient

`TestClient` is async, talks ASGI, and needs no extra. The `testing` extra only adds `httpx` for apps that use an HTTP client:

```python
from chirp.testing import TestClient

async with TestClient(app) as client:
    response = await client.get("/search", query={"q": "ap"})
    assert response.status == 200
    fragment = await client.get(
        "/search",
        query={"q": "ap"},
        headers={"HX-Request": "true", "HX-Target": "results"},
    )
    assert fragment.text.lstrip().startswith("<ul")
```

`client.get(path, *, headers=None, query=None)` and `client.post(path, *, headers=None, body=None, data=None, json=None)`.

## Pitfalls

- Install `bengal-chirp`. `import chirp` is the module; `pip install chirp` is a different project.
- `Page("search.html")` raises. Pass the block name: `Page("search.html", "results")`.
- `hx-target="#results"` must match an element id in the page. A missing id is a `chirp check` finding.
- Put `AppConfig(htmx=True)` on apps that use htmx attributes. Without it, Chirp does not inject the managed htmx scripts.
- `request.form()` and `request.json()` are async. `request.query.get` is sync.
- Multipart forms need `bengal-chirp[forms]`. Sessions need `bengal-chirp[sessions]` and `AppConfig.secret_key`.
- In Suspense templates, test deferred values with `{% if stats is deferred %}`, not `{% if stats %}`.
- Layouts compose. Page templates cannot override sibling layout blocks such as `page_scripts`. Put page scripts inside the content region.
- `EventStream` is for updates after load. Use `Suspense` or `Stream` for the first paint.
- Run the app and `chirp check` from the project directory. `AppConfig.template_dir` defaults to `"templates"` relative to the process working directory.
- Filesystem apps call `app.mount_pages()` (default directory `pages`) and typically return `Page.mounted("dashboard/page.html", **context)`.
- Chirp is alpha. Check the public API and changelog before upgrading.

## Docs

- Site: https://lbliii.github.io/chirp/
- Docs: https://lbliii.github.io/chirp/docs/
- Install: https://lbliii.github.io/chirp/docs/get-started/installation/
- Search walkthrough: https://lbliii.github.io/chirp/docs/get-started/search/
- Return values: https://lbliii.github.io/chirp/docs/about/core-concepts/return-values/
- CLI: https://lbliii.github.io/chirp/docs/reference/cli/
- API: https://lbliii.github.io/chirp/docs/reference/api/
- Testing: https://lbliii.github.io/chirp/docs/quality/testing/test-client/
