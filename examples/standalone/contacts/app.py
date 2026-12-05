"""Contacts — htmx CRUD with validation, OOB swaps, and response headers.

The canonical htmx demo pattern built with chirp. Exercises every htmx
ergonomic feature: ValidationError for 422 form errors, OOB for
multi-fragment updates, and chainable HX-* response headers.

Run:
    python app.py
"""

import threading
from dataclasses import dataclass, replace
from pathlib import Path

from chirp import OOB, App, AppConfig, Fragment, Page, Request, Response, ValidationError
from chirp.validation import email as email_rule
from chirp.validation import max_length, required, validate

TEMPLATES_DIR = Path(__file__).parent / "templates"

config = AppConfig(template_dir=TEMPLATES_DIR, htmx=True)
app = App(config=config)

# ---------------------------------------------------------------------------
# Data model — frozen for free-threading safety
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Contact:
    id: int
    name: str
    email: str
    version: int = 0
    can_undo: bool = False


# ---------------------------------------------------------------------------
# In-memory storage — thread-safe for free-threading
# ---------------------------------------------------------------------------

_contacts: dict[int, Contact] = {}
_undo: dict[int, Contact] = {}
_lock = threading.Lock()
_next_id = 1

# Seed data so the first page load has content
_SEED = [
    ("Alice Johnson", "alice@example.com"),
    ("Bob Smith", "bob@example.com"),
    ("Carol Williams", "carol@example.com"),
]


def _seed() -> None:
    global _next_id
    with _lock:
        for name, email in _SEED:
            _contacts[_next_id] = Contact(id=_next_id, name=name, email=email)
            _next_id += 1


_seed()


def _get_contacts() -> list[Contact]:
    with _lock:
        return list(_contacts.values())


def _get_contact(contact_id: int) -> Contact | None:
    with _lock:
        return _contacts.get(contact_id)


def _add_contact(name: str, email: str) -> Contact:
    global _next_id
    with _lock:
        contact = Contact(id=_next_id, name=name, email=email)
        _next_id += 1
        _contacts[contact.id] = contact
        return contact


def _update_contact(contact_id: int, name: str, email: str) -> Contact | None:
    with _lock:
        current = _contacts.get(contact_id)
        if current is None:
            return None
        updated = replace(
            current, name=name, email=email, version=current.version + 1, can_undo=True
        )
        _undo[contact_id] = current
        _contacts[contact_id] = updated
        return updated


def _delete_contact(contact_id: int) -> None:
    with _lock:
        _contacts.pop(contact_id, None)
        _undo.pop(contact_id, None)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_CONTACT_RULES = {
    "name": [required, max_length(100)],
    "email": [required, email_rule],
}

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/", name="index")
def index(request: Request):
    """Full page or fragment depending on htmx request."""
    contacts = _get_contacts()
    return Page(
        "contacts.html", "contact_table", contacts=contacts, count=len(contacts), errors={}, form={}
    )


@app.route("/contacts", methods=["POST"], name="contacts.add")
async def add_contact(request: Request):
    """Add a contact — returns OOB (table + count) or ValidationError."""
    form = await request.form()
    result = validate(form, _CONTACT_RULES)
    if not result:
        return ValidationError(
            "contacts.html",
            "contact_form",
            retarget="#form-section",
            errors=result.errors,
            form={"name": form.get("name", ""), "email": form.get("email", "")},
        )

    name = form.get("name", "")
    contact_email = form.get("email", "")
    _add_contact(name, contact_email)
    contacts = _get_contacts()
    return OOB(
        Fragment("contacts.html", "contact_table", contacts=contacts),
        Fragment(
            "contacts.html",
            "contact_count",
            target="contact-count",
            count=len(contacts),
        ),
    )


@app.route("/contacts/search", name="contacts.search")
def search(request: Request):
    """Search contacts by name — returns the table fragment."""
    q = (request.query.get("q") or "").strip().lower()
    contacts = _get_contacts()
    if q:
        contacts = [c for c in contacts if q in c.name.lower() or q in c.email.lower()]
    return Fragment("contacts.html", "contact_table", contacts=contacts)


@app.route("/contacts/{contact_id}/edit", name="contacts.edit")
def edit_contact(request: Request, contact_id: int):
    """Render the selected editor inline or inside a bookmarked Contacts page."""
    contact = _get_contact(contact_id)
    if contact is None:
        return ("Contact not found", 404)
    contacts = [] if request.is_narrow_fragment else _get_contacts()
    return (
        Page(
            "contacts.html",
            "edit_row",
            contact=contact,
            editing_id=contact_id,
            contacts=contacts,
            count=len(contacts),
        ),
        200,
        {"HX-Push-Url": f"/contacts/{contact_id}/edit"},
    )


@app.route("/contacts/{contact_id}", methods=["PUT"], name="contacts.save")
async def save_contact(request: Request, contact_id: int):
    """Save an edited contact — returns OOB (row + count) or ValidationError."""
    form = await request.form()
    name = form.get("name", "")
    contact_email = form.get("email", "")
    result = validate(form, _CONTACT_RULES)
    if not result:
        if _get_contact(contact_id) is None:
            return ("Contact not found", 404)
        return ValidationError(
            "contacts.html",
            "edit_row",
            errors=result.errors,
            contact=Contact(id=contact_id, name=name, email=contact_email),
        )

    updated = _update_contact(contact_id, name, contact_email)
    if updated is None:
        return ("Contact not found", 404)

    contacts = _get_contacts()
    return (
        OOB(
            Fragment("contacts.html", "contact_row", contact=updated),
            Fragment(
                "contacts.html",
                "contact_count",
                target="contact-count",
                count=len(contacts),
            ),
        ),
        200,
        {"HX-Push-Url": "/"},
    )


@app.route("/contacts/{contact_id}/cancel", name="contacts.cancel")
def cancel_edit(contact_id: int):
    """Restore one display row without changing the saved contact."""
    contact = _get_contact(contact_id)
    if contact is None:
        return ("Contact not found", 404)
    return Fragment("contacts.html", "contact_row", contact=contact), 200, {"HX-Push-Url": "/"}


@app.route("/contacts/{contact_id}/undo/{version}", methods=["POST"], name="contacts.undo")
def undo_contact(contact_id: int, version: int):
    """Consume the latest save's undo snapshot only if its version still matches."""
    with _lock:
        current = _contacts.get(contact_id)
        if current is None:
            return ("Contact not found", 404)
        if not current.can_undo or current.version != version:
            return Response(body="").with_status(204)

        previous = _undo.pop(contact_id)
        restored = replace(previous, version=current.version + 1, can_undo=False)
        _contacts[contact_id] = restored

    return Fragment("contacts.html", "contact_row", contact=restored)


@app.route("/contacts/{contact_id}", methods=["DELETE"], name="contacts.delete")
def delete_contact_route(contact_id: int):
    """Delete a contact — returns updated table with HX-Trigger event."""
    _delete_contact(contact_id)
    contacts = _get_contacts()
    return (
        OOB(
            Fragment("contacts.html", "contact_table", contacts=contacts),
            Fragment("contacts.html", "contact_count", target="contact-count", count=len(contacts)),
        ),
        200,
        {"HX-Trigger": "contactDeleted"},
    )


if __name__ == "__main__":
    app.run()
