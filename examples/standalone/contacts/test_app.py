"""Tests for the contacts example — htmx CRUD, validation, OOB, response headers."""

import re

from chirp.testing import (
    TestClient,
    assert_fragment_contains,
    assert_fragment_not_contains,
    assert_hx_push_url,
    assert_hx_retarget,
    assert_hx_trigger,
    assert_is_fragment,
)

_FORM_CT = {"Content-Type": "application/x-www-form-urlencoded"}


class TestContactList:
    """GET / returns the contact list as a full page or fragment."""

    async def test_index_full_page(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 200
            assert "<html>" in response.text
            assert "Contacts" in response.text
            assert "Alice Johnson" in response.text

    async def test_index_fragment(self, example_app) -> None:
        """Fragment request returns just the table, not the full page."""
        async with TestClient(example_app) as client:
            response = await client.fragment("/")
            assert_is_fragment(response)
            assert_fragment_contains(response, "Alice Johnson")
            assert_fragment_not_contains(response, "<h1>")


class TestAddContact:
    """POST /contacts — add with validation and OOB count update."""

    async def test_add_valid(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/contacts",
                body=b"name=Dave+Brown&email=dave%40example.com",
                headers=_FORM_CT,
            )
            assert response.status == 200
            assert "Dave Brown" in response.text

    async def test_add_invalid_empty_name(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/contacts",
                body=b"name=&email=test%40example.com",
                headers=_FORM_CT,
            )
            assert response.status == 422
            assert "required" in response.text.lower()

    async def test_add_invalid_bad_email(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/contacts",
                body=b"name=Test&email=not-an-email",
                headers=_FORM_CT,
            )
            assert response.status == 422
            assert "valid email" in response.text.lower()

    async def test_add_retargets_on_error(self, example_app) -> None:
        """ValidationError includes HX-Retarget to swap errors into the form."""
        async with TestClient(example_app) as client:
            response = await client.post(
                "/contacts",
                body=b"name=&email=",
                headers=_FORM_CT,
            )
            assert response.status == 422
            assert_hx_retarget(response, "#form-section")

    async def test_add_updates_count_oob(self, example_app) -> None:
        """Successful add returns an OOB fragment to update the count badge."""
        async with TestClient(example_app) as client:
            response = await client.post(
                "/contacts",
                body=b"name=Eve+White&email=eve%40example.com",
                headers=_FORM_CT,
            )
            assert response.status == 200
            assert "hx-swap-oob" in response.text
            assert "contact-count" in response.text


class TestEditContact:
    """GET /contacts/{id}/edit and PUT /contacts/{id}."""

    async def test_edit_form(self, example_app) -> None:
        """GET /contacts/1/edit returns the inline edit fragment."""
        async with TestClient(example_app) as client:
            response = await client.get("/contacts/1/edit", headers={"HX-Request": "true"})
            assert response.status == 200
            assert "<table" not in response.text
            assert 'name="name"' in response.text
            assert "Alice Johnson" in response.text

    async def test_edit_pushes_url(self, example_app) -> None:
        """The edit fragment pushes a bookmarkable URL."""
        async with TestClient(example_app) as client:
            response = await client.get("/contacts/1/edit", headers={"HX-Request": "true"})
            assert_hx_push_url(response, "/contacts/1/edit")

    async def test_save_valid(self, example_app) -> None:
        """PUT /contacts/1 with valid data returns the updated row + OOB count."""
        async with TestClient(example_app) as client:
            response = await client.put(
                "/contacts/1",
                body=b"name=Alice+Updated&email=alice2%40example.com",
                headers=_FORM_CT,
            )
            assert response.status == 200
            assert "Alice Updated" in response.text
            assert "hx-swap-oob" in response.text

    async def test_save_invalid(self, example_app) -> None:
        """PUT /contacts/1 with bad data returns 422."""
        async with TestClient(example_app) as client:
            response = await client.put(
                "/contacts/1",
                body=b"name=&email=bad",
                headers=_FORM_CT,
            )
            assert response.status == 422
            assert "required" in response.text.lower()


class TestDeleteContact:
    """DELETE /contacts/{id} — removes contact and fires HX-Trigger."""

    async def test_delete(self, example_app) -> None:
        """Delete removes the contact from the table."""
        async with TestClient(example_app) as client:
            response = await client.delete("/contacts/1")
            assert response.status == 200
            assert_fragment_not_contains(response, "Alice Johnson")
            assert_fragment_contains(response, "Bob Smith")

    async def test_delete_fires_hx_trigger(self, example_app) -> None:
        """Delete response includes HX-Trigger: contactDeleted."""
        async with TestClient(example_app) as client:
            response = await client.delete("/contacts/1")
            assert_hx_trigger(response, "contactDeleted")


class TestSearchContacts:
    """GET /contacts/search?q= — filters contacts by name/email."""

    async def test_search_matches(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/contacts/search?q=alice")
            assert response.status == 200
            assert "Alice Johnson" in response.text
            assert "Bob Smith" not in response.text

    async def test_search_empty(self, example_app) -> None:
        """No match returns the table with the empty-state message."""
        async with TestClient(example_app) as client:
            response = await client.get("/contacts/search?q=zzzzz")
            assert response.status == 200
            assert "No contacts found" in response.text


def _undo_action(response, contact_id: int) -> str:
    action = re.search(rf'hx-post="(/contacts/{contact_id}/undo/\d+)"', response.text)
    assert action is not None, "A successful save should expose a versioned Undo action"
    return action.group(1)


async def test_undo_restores_only_the_current_version_once(example_app) -> None:
    async with TestClient(example_app) as client:
        first = await client.put(
            "/contacts/1",
            body=b"name=Alice+One&email=alice1%40example.com",
            headers=_FORM_CT,
        )
        assert first.status == 200
        first_undo = _undo_action(first, 1)

        second = await client.put(
            "/contacts/1",
            body=b"name=Alice+Two&email=alice2%40example.com",
            headers=_FORM_CT,
        )
        assert second.status == 200
        second_undo = _undo_action(second, 1)
        assert second_undo != first_undo

        other = await client.put(
            "/contacts/2",
            body=b"name=Bob+Updated&email=bob2%40example.com",
            headers=_FORM_CT,
        )
        assert other.status == 200

        stale = await client.post(first_undo)
        assert stale.status == 204
        current = await client.get("/contacts/1/edit")
        assert_fragment_contains(current, "Alice Two")
        assert_fragment_contains(current, "alice2@example.com")

        undo = await client.post(second_undo)
        assert undo.status == 200
        assert_fragment_contains(undo, "Alice One")
        assert_fragment_contains(undo, "alice1@example.com")
        assert (await client.post(second_undo)).status == 204
        assert (await client.post(first_undo)).status == 204

        current = await client.get("/contacts/1/edit")
        assert_fragment_contains(current, "Alice One")
        assert_fragment_contains(current, "alice1@example.com")

        third = await client.put(
            "/contacts/1",
            body=b"name=Alice+Three&email=alice3%40example.com",
            headers=_FORM_CT,
        )
        assert third.status == 200
        assert (await client.post(second_undo)).status == 204
        newest = await client.get("/contacts/1/edit")
        assert_fragment_contains(newest, "Alice Three")
        assert_fragment_contains(newest, "alice3@example.com")

        other = await client.get("/contacts/2/edit")
        assert_fragment_contains(other, "Bob Updated")
        assert_fragment_contains(other, "bob2@example.com")


async def test_undo_does_not_restore_a_missing_or_deleted_contact(example_app) -> None:
    async with TestClient(example_app) as client:
        save = await client.put(
            "/contacts/1",
            body=b"name=Alice+Updated&email=alice2%40example.com",
            headers=_FORM_CT,
        )
        assert save.status == 200
        undo_action = _undo_action(save, 1)
        unknown_action = undo_action.replace("/contacts/1/", "/contacts/999/")
        assert (await client.post(unknown_action)).status == 404
        assert (await client.delete("/contacts/1")).status == 200
        assert (await client.post(undo_action)).status == 404
        assert (await client.get("/contacts/1/edit")).status == 404
