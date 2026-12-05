"""Actions for /contacts/{contact_id} — dispatched via _action form field on POST."""

from contacts_shell_store import CONTACT_RULES, normalize_query, page_context, store

from chirp import OOB, FormAction, Fragment, Request, Template, ValidationError
from chirp.pages.actions import action
from chirp.validation import validate


@action("save")
def save_contact(
    contact,
    request: Request,
    name="",
    email="",
    group="",
    role="",
    phone="",
    q="",
    group_filter=None,
    shell_actions=None,
):
    query = normalize_query(q)
    group_filter = normalize_query(group if group_filter is None else group_filter)
    form = {"name": name, "email": email}
    result = validate(form, CONTACT_RULES)
    if not result:
        context = page_context(
            query,
            group_filter,
            editing_contact_id=contact.id,
            edit_form={"name": name, "email": email, "role": role, "phone": phone, "group": group},
            edit_errors=result.errors,
        )
        if not request.is_htmx:
            return Template("contacts/directory.html", shell_actions=shell_actions, **context), 422
        return ValidationError(
            "contacts/page.html", "contacts_page", retarget="#contacts-page", **context
        )

    updated = store.update(
        contact.id,
        name=name,
        email=email,
        group=group or contact.group,
        role=role,
        phone=phone,
    )
    if updated is None:
        return ("Contact not found", 404)

    return FormAction(
        request.url_for("contacts", q=query or None, group=group_filter or None),
        Fragment(
            "contacts/page.html",
            "contacts_page",
            status_message="Contact saved.",
            **page_context(query, group_filter),
        ),
        trigger="contactSaved",
    )


@action("delete")
def delete_contact(
    contact, request: Request, q="", group="", group_filter=None, shell_actions=None
):
    query = normalize_query(q)
    group_filter = normalize_query(group if group_filter is None else group_filter)
    store.delete(contact.id)
    context = page_context(query, group_filter)
    if request.is_htmx:
        return (
            OOB(
                Fragment("contacts/page.html", "delete_row", deleted_contact_id=contact.id),
                Fragment(
                    "contacts/page.html",
                    "contacts_summary",
                    target="contacts-summary",
                    swap="innerHTML",
                    **context,
                ),
                Fragment(
                    "contacts/page.html",
                    "contacts_filters",
                    target="contacts-filters",
                    swap="innerHTML",
                    **context,
                ),
                Fragment(
                    "contacts/page.html",
                    "contacts_empty",
                    target="contacts-empty",
                    swap="innerHTML",
                    **context,
                ),
                Fragment(
                    "contacts/page.html",
                    "contacts_status",
                    target="contacts-status",
                    swap="innerHTML",
                    status_message="Contact deleted.",
                ),
            ),
            200,
            {"HX-Trigger": "contactDeleted"},
        )
    return (
        Template(
            "contacts/directory.html",
            shell_actions=shell_actions,
            status_message="Contact deleted.",
            **context,
        ),
        200,
        {"HX-Trigger": "contactDeleted"},
    )
