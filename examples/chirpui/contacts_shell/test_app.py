"""Tests for the contacts shell example."""

from chirp.testing import (
    RouteSmokeCase,
    TestClient,
    assert_hx_trigger,
    assert_no_full_document,
    assert_route_smoke,
)
from tests.helpers.auth import extract_csrf_token, extract_session_cookie

_FORM_CT = {"Content-Type": "application/x-www-form-urlencoded"}
_COOKIE_NAME = "chirp_session"


async def _csrf_headers(client: TestClient, path: str = "/contacts") -> dict[str, str]:
    page = await client.get(path)
    token = extract_csrf_token(page.text)
    cookie = extract_session_cookie(page, cookie_name=_COOKIE_NAME)
    headers = {**_FORM_CT}
    if cookie:
        headers["Cookie"] = f"{_COOKIE_NAME}={cookie}"
    if token:
        headers["X-CSRF-Token"] = token
    return headers


class TestContactsShell:
    async def test_contacts_page_renders_full_shell(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/contacts")
            assert response.status == 200
            assert "Team Directory" in response.text
            assert "New contact" in response.text
            assert 'id="contacts-page"' in response.text
            assert 'data-chirp-htmx-version="4.0.2"' in response.text

    async def test_boosted_contacts_page_renders_selectable_shell_outlet(self, example_app) -> None:
        async with TestClient(example_app) as client:
            responses = await assert_route_smoke(
                client,
                [
                    RouteSmokeCase(
                        "/contacts",
                        mode="boosted",
                        template="contacts/page.html",
                        block="page_root",
                        target="main",
                    )
                ],
            )
            response = responses[("/contacts", "boosted")]
            assert response.status == 200
            assert 'id="page-content"' in response.text
            assert 'id="contacts-page"' in response.text
            assert 'id="page-root"' in response.text

    async def test_add_success(self, example_app) -> None:
        async with TestClient(example_app) as client:
            headers = await _csrf_headers(client)
            response = await client.post(
                "/contacts",
                body=b"_action=create&name=Zara+Example&email=zara%40example.com&q=&group_filter=",
                headers=headers,
            )
            assert response.status == 200
            assert "Zara Example" in response.text

    async def test_group_filter(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/contacts?group=Design")
            assert response.status == 200
            assert "Carol Williams" in response.text
            assert "Alice Chen" not in response.text

    async def test_selection_preview_binds_repeated_contact_ids(self, example_app) -> None:
        async with TestClient(example_app) as client:
            headers = await _csrf_headers(client)
            response = await client.post(
                "/contacts/selection",
                data={"contact_ids": ["1", "3"]},
                headers=headers,
            )
            assert response.status == 200
            assert_no_full_document(response)
            assert "Alice Chen" in response.text
            assert "Carol Williams" in response.text

    async def test_edit_route_opens_inline_editor(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/contacts/1/edit?q=alice")
            assert response.status == 200
            assert 'id="contact-edit-1"' in response.text
            assert 'value="Alice Chen"' in response.text

    async def test_save_success(self, example_app) -> None:
        async with TestClient(example_app) as client:
            headers = await _csrf_headers(client, "/contacts/1/edit?q=alice")
            response = await client.post(
                "/contacts/1",
                body=b"_action=save&name=Betty+Jones&email=betty%40example.com&q=&group=Engineering",
                headers={**headers, "HX-Request": "true", "HX-Request-Type": "partial"},
            )
            assert response.status == 200
            assert_hx_trigger(response, "contactSaved")
            assert "Betty Jones" in response.text

    async def test_delete_success_triggers_feedback(self, example_app) -> None:
        async with TestClient(example_app) as client:
            headers = await _csrf_headers(client)
            response = await client.post(
                "/contacts/1",
                body=b"_action=delete&q=",
                headers=headers,
            )
            assert response.status == 200
            assert_hx_trigger(response, "contactDeleted")
            assert "Alice Chen" not in response.text

    async def test_managed_delete_updates_only_the_deleted_row_and_directory_regions(
        self, example_app
    ) -> None:
        async with TestClient(example_app) as client:
            headers = await _csrf_headers(client, "/contacts?group=Engineering&q=Bob")
            response = await client.post(
                "/contacts/2",
                body=b"_action=delete&q=Bob&group_filter=Engineering",
                headers={**headers, "HX-Request": "true", "HX-Request-Type": "partial"},
            )
            assert response.status == 200
            assert_hx_trigger(response, "contactDeleted")
            assert_no_full_document(response)
            assert 'hx-target="#contact-2" hx-swap="delete"' in response.text
            for target in ("contacts-summary", "contacts-filters", "contacts-empty"):
                assert f'id="{target}" hx-swap-oob="innerHTML"' in response.text
            assert "No contacts found" in response.text
            assert "Engineering (3)" in response.text
            assert "All (11)" in response.text
            assert 'id="contact-1"' not in response.text

    async def test_native_invalid_edit_keeps_its_filter_and_correction_updates_the_group(
        self, example_app
    ) -> None:
        async with TestClient(example_app) as client:
            headers = await _csrf_headers(client, "/contacts/1/edit?q=Alice&group=Engineering")
            invalid = await client.post(
                "/contacts/1",
                data={
                    "_action": "save",
                    "name": " ",
                    "email": "alice@example.com",
                    "group": "Design",
                    "role": "Draft role",
                    "q": "Alice",
                    "group_filter": "Engineering",
                },
                headers=headers,
            )
            assert invalid.status == 422
            assert "<html" in invalid.text
            assert "Engineering Team" in invalid.text
            assert 'value="Draft role"' in invalid.text
            assert 'value="Design" selected' in invalid.text
            assert "This field is required" in invalid.text

            saved = await client.post(
                "/contacts/1",
                data={
                    "_action": "save",
                    "name": "Alice Updated",
                    "email": "alice@example.com",
                    "group": "Design",
                    "role": "Draft role",
                    "q": "Alice",
                    "group_filter": "Engineering",
                },
                headers=headers,
            )
            assert saved.status == 303
            assert saved.header("location") == "/contacts?q=Alice&group=Engineering"
            filtered = await client.get(saved.header("location"))
            assert "Engineering Team" in filtered.text
            assert "No contacts found" in filtered.text
            design = await client.get("/contacts?group=Design&q=Alice")
            assert "Alice Updated" in design.text
            assert "Draft role" in design.text

    async def test_contact_detail_page(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/contacts/1")
            assert response.status == 200
            assert "Alice Chen" in response.text
            assert "Contact Details" in response.text

    def test_example_app_passes_contract_check(self, example_app) -> None:
        example_app.check()
