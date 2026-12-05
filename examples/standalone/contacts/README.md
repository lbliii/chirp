# Contacts

Contacts uses Chirp’s managed htmx 4.0.2 bundle. Open two rows for editing and
type in both. Clear the name in the first row and save it to see its validation
error. Correct the name, save again, then choose **Undo** to restore that
contact’s previous saved values. The other row keeps its draft and selection
because each edit response replaces only the row it belongs to. Opening or
restoring an edit URL loads the full table with that row in edit mode.

Drafts live in their input elements. Searching, adding, or deleting a contact
refreshes the table. Undo is one level per contact and uses the in-memory
server store. A second save supersedes the first Undo action.

## Run

```bash
PYTHONPATH=src python examples/standalone/contacts/app.py
```

## Test

```bash
pytest examples/standalone/contacts/
```
