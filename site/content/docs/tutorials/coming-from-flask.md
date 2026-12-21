---
title: "Translate a Flask application to Chirp"
description: "Map familiar Flask routing and template patterns to Chirp handlers and return types."
draft: false
weight: 10
lang: en
type: doc
tags: [tutorial, flask, migration]
keywords: [flask, migration, translate, side-by-side, comparison]
category: tutorial
nav_title: "Coming from Flask"
---

## Overview

If you know Flask, most of Chirp is a one-line rename — same routes, same templates, same filters. The one new habit: in Chirp [[docs/about/core-concepts/return-values|the return type is the intent]]. You return a value that says *what* to render (`Template(...)`, `Fragment(...)`, a dict for JSON) instead of calling `render_template()` or `jsonify()`.

This page maps every Flask move you know to its Chirp equivalent, then shows the handful of things Chirp adds.

## Port one Flask search route

A reader bookmarks `/search?q=tea`. Before changing the template, check
that the same bookmark still selects tea. Run this as a Python script
with Flask and Chirp installed.

```python
import asyncio
from flask import Flask, request as flask_request
from chirp import App, Request
from chirp.testing import TestClient

old = Flask(__name__)
new = App()

def results(term):
    return "Results for tea" if term == "tea" else "Results for all"

@old.get("/search")
def old_search():
    return results(flask_request.args.get("q", "all"))

@new.route("/search")
def new_search(request: Request):
    return results(request.query.get("q", "all"))

async def check():
    client = old.test_client()
    async with TestClient(new) as migrated:
        for url, term in [("/search?q=tea", "tea"), ("/search", "all")]:
            before = client.get(url)
            after = await migrated.get(url)
            assert before.status_code == after.status == 200
            assert before.get_data(as_text=True) == after.text == f"Results for {term}"

asyncio.run(check())
```

A silent run verifies the bookmark and the default search. Flask reads
the current request through a proxy. Chirp hands it to the route. These
test clients skip your reverse proxy. If the deployed bookmark shows
only the results, [check which response the cache saved](https://lbliii.github.io/chirp/docs/get-started/search/#why-the-search-form-disappears-behind-a-cache).
For failures later in the request, [trace the page through the stack](https://lbliii.github.io/lbliii/python-web-troubleshooting/).

## App Setup

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
from flask import Flask

app = Flask(__name__)
app.config["SECRET_KEY"] = "secret"
```

```python title="Chirp"
# Chirp
from chirp import App, AppConfig

config = AppConfig(secret_key="secret")
app = App(config=config)
```
::::

Chirp uses a frozen dataclass instead of a dict. No `app.config["SECRET_KEY"]` typos.

## Routes

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
@app.route("/users/<int:id>")
def user(id):
    return render_template("user.html", user=get_user(id))
```

```python title="Chirp"
# Chirp
@app.route("/users/{id:int}")
def user(id: int):
    return Template("user.html", user=get_user(id))
```
::::

Differences:
- Path parameters use `{name:type}` instead of `<type:name>`
- Return `Template(...)` instead of calling `render_template()`
- Type annotations on handler parameters

## Request Access

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
from flask import request

@app.route("/search")
def search():
    q = request.args.get("q", "")
    return render_template("search.html", q=q)
```

```python title="Chirp"
# Chirp
from chirp import Request

@app.route("/search")
def search(request: Request):
    q = request.query.get("q", "")
    return Template("search.html", q=q)
```
::::

Differences:
- `request` is a parameter, not a global import
- `request.query` instead of `request.args`
- The request is frozen (immutable)

## JSON Responses

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
from flask import jsonify

@app.route("/api/users")
def api_users():
    return jsonify({"users": get_all_users()})
```

```python title="Chirp"
# Chirp
@app.route("/api/users")
def api_users():
    return {"users": get_all_users()}
```
::::

No `jsonify()` needed. Return a dict and Chirp serializes it as JSON.

:::{note}
Chirp's primary model is HTML return types. A returned dict is a convenience for small JSON islands — typeahead data, a counter poll — not a parallel REST serialization layer.
:::

## Error Handling

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
@app.errorhandler(404)
def not_found(error):
    return render_template("404.html"), 404
```

```python title="Chirp"
# Chirp
@app.error(404)
def not_found(request: Request):
    return Template("404.html", path=request.path)
```
::::

Chirp's error handlers use the same return-value system. No tuple return for status codes.

## Template Filters

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
@app.template_filter()
def currency(value):
    return f"${value:,.2f}"
```

```python title="Chirp"
# Chirp
@app.template_filter()
def currency(value: float) -> str:
    return f"${value:,.2f}"
```
::::

Identical decorator pattern. Chirp adds type annotations.

## Middleware

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask — separate before/after hooks
@app.before_request
def before():
    g.start = time.monotonic()

@app.after_request
def after(response):
    elapsed = time.monotonic() - g.start
    response.headers["X-Time"] = f"{elapsed:.3f}"
    return response
```

```python title="Chirp"
# Chirp — one function wraps the request
async def timing(request: Request, next: Next) -> Response:
    start = time.monotonic()
    response = await next(request)
    return response.with_header("X-Time", f"{time.monotonic() - start:.3f}")

app.add_middleware(timing)
```
::::

Chirp uses a single middleware function instead of separate before/after hooks.

## Sessions and Auth

::::{code-tabs}
:sync: flask-chirp

```python title="Flask"
# Flask
from flask import session, redirect
from flask_login import login_user, login_required

@app.route("/login", methods=["POST"])
def do_login():
    session["user_id"] = user.id
    login_user(user)
    return redirect("/dashboard")

@app.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html")
```

```python title="Chirp"
# Chirp
from chirp import login, logout, login_required, get_user, is_safe_url, Redirect, Template

@app.route("/login", methods=["POST"])
async def do_login(request: Request):
    form = await request.form()
    user = await verify_credentials(form["username"], form["password"])
    if user:
        login(user)  # regenerates session automatically
        next_url = request.query.get("next", "/dashboard")
        if not is_safe_url(next_url):
            next_url = "/dashboard"
        return Redirect(next_url)
    return Template("login.html", error="Invalid credentials")

@app.route("/dashboard")
@login_required
def dashboard():
    user = get_user()
    return Template("dashboard.html", user=user)
```
::::

Chirp has built-in `login()` / `logout()` helpers and `@login_required` — no Flask-Login equivalent needed. Both `login()` and `logout()` regenerate the session to prevent session fixation attacks. Use `is_safe_url()` to validate `?next=` redirects (prevents open redirects). Requires `SessionMiddleware` + `AuthMiddleware`. See [[docs/build-apps/request-pipeline/builtin|Built-in Middleware]] for setup, or [[docs/tutorials/auth-login-walkthrough|A Login That Is Correct by Default]] for the whole loop in one file.

## What Chirp Adds

Beyond Flask equivalents, Chirp offers:

- [[docs/build-apps/html-fragments/fragments|Fragment rendering]] — `Fragment("page.html", "block_name")` renders a named block
- [[docs/build-apps/streaming-updates/html-streaming|Streaming HTML]] — `Stream("page.html")` for progressive rendering
- [[docs/build-apps/streaming-updates/server-sent-events|Server-Sent Events]] — `EventStream(generator())` for real-time updates
- [[docs/quality/contracts-debugging|Typed contracts]] — `app.check()` validates htmx references at startup
- [[docs/about/thread-safety|Free-threading]] — designed for Python 3.14t from day one

## Quick Reference

| Flask | Chirp |
|-------|-------|
| `Flask(__name__)` | `App()` |
| `app.config["KEY"]` | `AppConfig(key=...)` |
| `render_template()` | `Template(...)` |
| `jsonify()` | Return a dict |
| `request.args` | `request.query` |
| `request` (global) | `request` (parameter) |
| `redirect()` | `Redirect(...)` |
| `session["key"]` | `get_session()["key"]` |
| `login_user(user)` | `login(user)` (regenerates session) |
| `@login_required` | `@login_required` |
| N/A | `is_safe_url(url)` |
| `@app.errorhandler` | `@app.error` |
| `<int:id>` | `{id:int}` |
| N/A | `Fragment(...)` |
| N/A | `Stream(...)` |
| N/A | `EventStream(...)` |

## Next Steps

- [[docs/tutorials/htmx-patterns|htmx Patterns]] -- Common htmx + Chirp workflows
- [[docs/get-started/quickstart|Quickstart]] -- Build your first app
- [[docs/build-apps/html-fragments/fragments|Fragments]] -- The key differentiator
