---
title: "Build live search with Python and htmx in one route"
nav_title: "One search page, two responses"
description: "Serve a full search page and update only its results with Chirp. Try the two-file example and diagnose a missing form behind a cache."
weight: 5
---

Type **ap** in the fruit search field. Pear disappears. The cursor stays in
the search field. Open the same query in another tab and you get the form
and the two matching fruits together.

## One URL, two responses

| Request to `/search?q=ap` | HTML you get |
| --- | --- |
| Visit the URL or submit the plain form | A document with the search field, apple and apricot |
| Send `HX-Request: true` and `HX-Target: results` | Just the results list with those two matches |

Disable JavaScript and submit the form to exercise the first path. The
second path leaves the input in place. A named [Kida block](https://lbliii.github.io/kida/docs/usage/components/)
keeps the markup in the same file. Django 6 also has [native template
partials](https://docs.djangoproject.com/en/6.0/ref/templates/language/#template-partials).
Here the route selects the response through a single `Page` return value.

## Run the example

Use Python 3.14 or later in a fresh [[docs/get-started/installation|virtual environment]].
[Download the two files](https://lbliii.github.io/chirp/fruit-search.zip) and unzip them,
or copy them from this page. In the directory containing `app.py`, run

```bash
python -m pip install bengal-chirp
python app.py
```

Open [the search page](http://127.0.0.1:8000/search). Type **ap**, then **zz**
for “No matches”. Clear the field to bring all three fruits back.

Chirp loads htmx from a CDN. If the script can't load, press **Find**.
The browser submits the same query and reloads the page.

## The Python route

Save this as `app.py`. The route reads `q` from the URL, filters the list and
passes the matches to a Kida template.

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

## The HTML template

Create a directory called `templates` beside `app.py`. Save this as
`templates/search.html`. Keep the form outside the block so the browser can
replace the list without disturbing the cursor.

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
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

Run the commands above from the folder containing `app.py`.
The form waits for a quarter second after you type, then asks for `/search`.

## Inspect the response

Open [the filtered page](http://127.0.0.1:8000/search?q=ap) in a new tab.
Compare that visit with typing **ap** in the original tab.

| Request to `/search?q=ap` | What Chirp sends |
| --- | --- |
| Open the link | The whole document, including the form with `ap` in the field |
| Type in the field | Only the `results` block, starting with `<ul id="results"` |

In a second terminal, compare the headers and the first line of HTML.

```bash
curl -i 'http://127.0.0.1:8000/search?q=ap'
curl -i -H 'HX-Request: true' -H 'HX-Target: results' 'http://127.0.0.1:8000/search?q=ap'
```

The second request carries htmx headers. `Page` uses the block name
`results` to pick the HTML to send. In the browser, `hx-target="#results"`
finds the element to replace. `outerHTML` replaces the list itself, so the
new list needs the same ID even when it's empty.

## Why the search form disappears behind a cache

Suppose typing **ap** works, but a colleague opens your link and sees
only apple and apricot. Both fruits are right. The missing form is the
clue. Someone who opens the link needs the whole page, even if the last
person to request that URL only needed a list.

```text
GET /search?q=ap
    ├── typing in the form  →  <ul id="results">…
    └── opening the link    →  <!doctype html>…<form>…<ul id="results">…
```

A cache that stores one response per URL can replay the first response
for both visits. Reverse the order and you can get a second form inside
the results. Chirp’s `Page` sends this header on **both** responses.

```http
Vary: HX-Request, HX-Request-Type
```

Repeat the two `curl -i` commands against your public URL. If the replies
are already identical locally, check that the route returns `Page` and
that the second request sends `HX-Request: true`. If they differ locally
but match in production, bypass the cache and compare again.

If bypassing restores the form, check that the proxy forwards both
request headers and respects [the response’s `Vary` header](https://htmx.org/docs/#caching).
If it can’t keep the variants separate, disable caching for this route.
Clear the old entry and try both visit orders. Opening the link must
always give you a working search field.

[Compare the two cache variants](https://lbliii.github.io/lbliii/htmx-cache-debugger/) with your own response headers. Remove private values first. The Python download requests the full page and the fragment without a proxy so you can isolate the cache.

## Find a broken connection

Change `hx-target="#results"` to `hx-target="#missing"` in the form.
From the directory containing `app.py`, run

```bash
PYTHONPATH=. chirp check app:app
```

In PowerShell, set `$env:PYTHONPATH = "."` before running `chirp check app:app`.

The checker warns that no element has the ID `missing`. Restore `#results` and run the check again.

Use [[docs/get-started/first-fragment-app|a form to add a note]] next. Its
POST handler always returns a `Fragment`. For a larger search example, try
[the book catalog](https://github.com/lbliii/chirp/tree/main/examples/standalone/search)
with sorting and shareable URLs.
