---
title: "Build a contacts editor with Chirp and htmx"
description: "Try a working CRUD form and inspect its validation errors, response headers and out-of-band updates."
draft: false
weight: 30
lang: en
type: doc
tags: [examples, htmx, forms, fragments, oob]
keywords: [contacts, crud, validation, oob, htmx]
category: examples
nav_title: "Contacts"
---

Start with [[docs/examples|the setup commands]], then
[edit two rows](#edit-two-rows-and-undo-a-save). Contacts keeps its records in
memory. Each edit updates just one row. Adding a contact changes both the table and the count.

## What It Teaches

- [[docs/about/core-concepts/return-values|`Page`]] for full-page vs. fragment negotiation
- [[docs/build-apps/html-fragments/fragments|`Fragment`]] for search and delete updates
- [[docs/build-apps/forms-data/forms-validation|`ValidationError`]] for 422 form re-renders
- [[docs/quality/contracts-debugging/oob-registry|`OOB`]] for updating the table and count in one response
- an `HX-Trigger` event that drives a toast after delete
- frozen dataclasses plus a lock for thread-safe in-memory state

## Edit two rows and undo a save

Contacts uses Chirp’s managed htmx 4.0.2 bundle. Open two rows and type a change
in each. Leave the first name empty and save. Its row shows the validation
error and the submitted values. Correct the name, save, and choose **Undo**.
The server restores the previous values for that contact. The second row keeps
the same inputs, so its unsaved text and selection survive all three responses.

The server remembers one save per contact. Each Undo action identifies the
save it can reverse. A newer save supersedes that action, and a successful
undo consumes it. Drafts last while their rows are on the page. Searching,
adding, or deleting refreshes the table.

## Run It

::::{code-tabs}

```bash title="Run"
uv run --group dev python examples/standalone/contacts/app.py
```

```bash title="Test"
uv run --group dev pytest examples/standalone/contacts/
```

::::

Then open `http://127.0.0.1:8000/`.

## One Response, Two Targets

Adding a contact updates two regions in a single response: the table re-renders,
and the heading's count badge swaps out of band. The handler returns one `OOB`
wrapping two `Fragment`s.

```python
@app.route("/contacts", methods=["POST"], name="contacts.add")
async def add_contact(request: Request):
    form = await request.form()
    result = validate(form, _CONTACT_RULES)
    if not result:
        return ValidationError(
            "contacts.html", "contact_form",
            retarget="#form-section",
            errors=result.errors,
            form={"name": form.get("name", ""), "email": form.get("email", "")},
        )

    _add_contact(form.get("name", ""), form.get("email", ""))
    contacts = _get_contacts()
    return OOB(
        Fragment("contacts.html", "contact_table", contacts=contacts),
        Fragment("contacts.html", "contact_count", target="contact-count", count=len(contacts)),
    )
```

*Source: [`examples/standalone/contacts/app.py`](https://github.com/lbliii/chirp/blob/main/examples/standalone/contacts/app.py).*

:::{tip} Scope swaps to explicit IDs
Each fragment targets one named block and one DOM id — the table swaps into
`#contact-table`, the count into `#contact-count`. Avoid broad `hx-target`
selectors: when a region is updated out of band, point it at the exact id it
owns so an `OOB` swap can never clobber an unrelated part of the page.
:::

## Source

- [`app.py`](https://github.com/lbliii/chirp/blob/main/examples/standalone/contacts/app.py)
- [`contacts.html`](https://github.com/lbliii/chirp/blob/main/examples/standalone/contacts/templates/contacts.html)
- [`test_app.py`](https://github.com/lbliii/chirp/blob/main/examples/standalone/contacts/test_app.py)

## Next

- [[docs/build-apps/forms-data/forms-validation|Forms and Validation]]
- [[docs/quality/contracts-debugging/oob-registry|OOB Registry]]
- [[docs/tutorials/htmx-patterns|htmx Patterns]]

:::{related}
:::
