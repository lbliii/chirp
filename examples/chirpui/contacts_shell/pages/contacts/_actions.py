"""Actions for /contacts — dispatched via _action form field on POST."""

from contacts_shell_store import CONTACT_RULES, normalize_query, page_context, store

from chirp import Fragment, Request, Template, ValidationError
from chirp.pages.actions import action
from chirp.validation import validate


@action("create")
def create_contact(
    request: Request,
    name="",
    email="",
    group="Engineering",
    role="",
    phone="",
    q="",
    group_filter="",
    shell_actions=None,
):
    query = normalize_query(q)
    gf = normalize_query(group_filter)
    form = {"name": name, "email": email}
    result = validate(form, CONTACT_RULES)
    if not result:
        context = page_context(
            query,
            gf,
            add_form={"name": name, "email": email, "group": group, "role": role, "phone": phone},
            add_errors=result.errors,
        )
        if not request.is_htmx:
            return Template("contacts/directory.html", shell_actions=shell_actions, **context), 422
        return ValidationError(
            "contacts/page.html", "contacts_page", retarget="#contacts-page", **context
        )

    store.add(name=name, email=email, group=group, role=role, phone=phone)
    context = {"status_message": "Contact created.", **page_context(query, gf)}
    response = (
        Fragment("contacts/page.html", "contacts_page", **context)
        if request.is_htmx
        else Template("contacts/directory.html", shell_actions=shell_actions, **context)
    )
    return response, 200, {"HX-Trigger": "contactCreated"}
