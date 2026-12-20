---
title: Add a note with a form
description: Return a list after a POST, then test the page and the fragment.
draft: false
weight: 15
lang: en
type: doc
tags: [getting-started, fragments, htmx, testing]
keywords: [first app, page, fragment, htmx, form, chirp check]
category: onboarding
---

## What You Will Build

Add a note and watch the list change. The POST route always sends a
`Fragment`. Compare it with the [[docs/get-started/search|search route]], which can also serve a full page.

Use a fresh folder and a [[docs/get-started/installation|Python environment with Chirp installed]].
Keep this exercise local. It holds notes in one worker's memory, loses them on restart
and omits authentication and CSRF protection. The form requires htmx.
For a project with those protections, [[docs/get-started/quickstart|use the starter]].

## Build And Run

Make the project directory and its template/test folders:

```bash
mkdir notes-app
cd notes-app
mkdir templates tests
```

Create `app.py`. The `/` handler returns `Page`, which auto-negotiates: a browser
gets the full document, an htmx request gets just the `notes_list` block. The POST
handler always returns that block as a `Fragment`.

```python
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from chirp import App, AppConfig, Fragment, Page, Request


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    body: str


app = App(config=AppConfig(workers=1, template_dir=Path(__file__).parent / "templates"))

_lock = Lock()
_next_id = 3
_notes = [
    Note(1, "Buy apples."),
    Note(2, "Pack lunch."),
]


def _all_notes() -> list[Note]:
    with _lock:
        return list(_notes)


def _add_note(body: str) -> None:
    global _next_id
    body = body.strip()
    if not body:
        return
    with _lock:
        _notes.append(Note(_next_id, body))
        _next_id += 1


@app.route("/", name="notes")
def notes(request: Request):
    return Page("notes.html", "notes_list", notes=_all_notes())


@app.route("/notes", methods=["POST"], name="notes.add")
async def add_note(request: Request):
    form = await request.form()
    _add_note(form.get("body", ""))
    return Fragment("notes.html", "notes_list", notes=_all_notes())


if __name__ == "__main__":
    app.run()
```

Create `templates/notes.html`. The `notes_list` block is the unit both handlers
render — once inside the full page, once on its own for the swap.

```html
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Notes</title>
  <script src="https://cdn.jsdelivr.net/npm/htmx.org@2.0.10/dist/htmx.min.js"></script>
</head>
<body>
  <main>
    <h1>Notes</h1>

    <form hx-post="{{ url_for('notes.add') }}"
          hx-target="#notes-list"
          hx-swap="outerHTML"
          hx-on::after-request="if (event.detail.successful) this.reset()">
      <label>Note <input name="body" required></label>
      <button type="submit">Add</button>
    </form>

    {% block notes_list %}
    <ul id="notes-list">
      {% for note in notes %}
      <li>{{ note.body }}</li>
      {% end %}
    </ul>
    {% endblock %}
  </main>
</body>
</html>
```

Start the dev server:

```bash
python app.py
```

Open [Notes](http://127.0.0.1:8000/), enter **Call the bakery** and press **Add**.
The form sends `POST /notes`. The response contains the `notes_list` block,
including your new note. This example loads htmx 2.0.10 from a CDN for its
form reset handler.

## Check The Contract

Check the route and template names from the directory containing `app.py`.

```bash
PYTHONPATH=. chirp check app:app
```

Rename the `notes_list` block in the template and run the command again.
Look for the missing block in the report. Restore the name before continuing.

Expect a warning about missing security headers in this local example.
For a deployed app, [[docs/quality/deployment/auth-hardening|configure the security middleware]]
and resolve warnings before enabling the stricter CI check below.

```bash
PYTHONPATH=. chirp check app:app --warnings-as-errors
```

## Add A Smoke Test

Install the testing extra if you did not already:

```bash
python -m pip install "bengal-chirp[testing]" pytest pytest-asyncio
```

Create `tests/test_notes.py`. Chirp's
[[docs/quality/testing/test-client|TestClient]] opens the page and submits the form.
The second request carries the `HX-Request` header that htmx sends.

```python
import pytest

from app import app
from chirp.testing import TestClient


@pytest.mark.asyncio
async def test_notes_page_and_fragment() -> None:
    async with TestClient(app) as client:
        page = await client.get("/")
        assert page.status == 200
        assert "<html" in page.text
        assert "Buy apples." in page.text

        fragment = await client.post(
            "/notes",
            data={"body": "Call the bakery."},
            headers={"HX-Request": "true"},
        )
        assert fragment.status == 200
        assert "<html" not in fragment.text
        assert 'id="notes-list"' in fragment.text
        assert "Call the bakery." in fragment.text
```

From the directory containing `app.py`, run

```bash
python -m pytest
```

## Where To Go Next

- [[docs/about/core-concepts/return-values|Return Values]] explains when to choose `Template`, `Page`, `Fragment`, `OOB`, `Suspense`, `Stream`, and `EventStream`.
- [[docs/build-apps/html-fragments/fragments|Fragments]] covers named block rendering and htmx targeting in more detail.
- [[docs/examples|Examples]] points to larger runnable apps with validation, OOB updates, SSE, and app shells.
