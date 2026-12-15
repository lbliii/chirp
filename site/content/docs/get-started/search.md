---
title: One search page, two responses
description: Serve a full page and an htmx results fragment from a single Python route.
weight: 5
---

Install `bengal-chirp` on Python 3.14+ and create a directory named `templates`.
The application owns the HTML. The form also works when the browser cannot load htmx.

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

Save this as `templates/search.html`.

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

## Inspect the response

In a second terminal request the same URL twice.

```bash
curl 'http://127.0.0.1:8000/search?q=ap'
curl -H 'HX-Request: true' -H 'HX-Target: results' 'http://127.0.0.1:8000/search?q=ap'
```

The first response includes the form. The second contains just the list, including its
`id` so the next update still has a target. Try **zz** for the empty state.

## Find a broken connection

Change `hx-target` to `#missing`. From the project root run
`PYTHONPATH=. chirp check app:app`. The checker warns that no element has
the ID `missing`. Restore `#results` and run the check again.
The route names a template block, while `hx-target` selects a browser element.
Keep both contracts in your tests.

Continue with [[docs/get-started/first-fragment-app|forms and fragments]] or
[[docs/about/core-concepts/return-values|typed returns]].
