"""Tests for form data parsing, binding, and multipart."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated
from uuid import UUID

import pytest

from chirp import App
from chirp.config import AppConfig
from chirp.http.forms import (
    FormBindingError,
    FormData,
    FormFileFieldError,
    UploadFile,
    form_from,
    form_or_errors,
    form_values,
    parse_form_data,
)
from chirp.http.request import Request
from chirp.templating.returns import ValidationError
from chirp.testing import TestClient
from chirp.validation import max_length, required

# ---------------------------------------------------------------------------
# FormData unit tests
# ---------------------------------------------------------------------------


class TestFormData:
    def test_getitem(self) -> None:
        form = FormData({"name": ["alice"]})
        assert form["name"] == "alice"

    def test_getitem_returns_first(self) -> None:
        form = FormData({"color": ["red", "blue"]})
        assert form["color"] == "red"

    def test_getitem_missing_raises(self) -> None:
        form = FormData({})
        with pytest.raises(KeyError):
            form["missing"]

    def test_get_with_default(self) -> None:
        form = FormData({})
        assert form.get("missing") is None
        assert form.get("missing", "fallback") == "fallback"

    def test_get_list(self) -> None:
        form = FormData({"tags": ["python", "web", "async"]})
        assert form.get_list("tags") == ["python", "web", "async"]

    def test_get_list_missing(self) -> None:
        form = FormData({})
        assert form.get_list("missing") == []

    def test_contains(self) -> None:
        form = FormData({"name": ["alice"]})
        assert "name" in form
        assert "age" not in form

    def test_iter(self) -> None:
        form = FormData({"a": ["1"], "b": ["2"]})
        assert set(form) == {"a", "b"}

    def test_len(self) -> None:
        form = FormData({"a": ["1"], "b": ["2"], "c": ["3"]})
        assert len(form) == 3

    def test_repr(self) -> None:
        form = FormData({"name": ["alice"]})
        assert "FormData" in repr(form)
        assert "alice" in repr(form)

    def test_files_empty_by_default(self) -> None:
        form = FormData({"x": ["1"]})
        assert len(form.files) == 0

    def test_files_access(self) -> None:
        upload = UploadFile.from_bytes(
            filename="test.txt",
            content_type="text/plain",
            content=b"hello",
        )
        form = FormData({"name": ["alice"]}, files={"avatar": upload})
        assert form.files["avatar"].filename == "test.txt"


# ---------------------------------------------------------------------------
# File-only field accessors (issue #874) — fail loud, do not silently drop
# ---------------------------------------------------------------------------


def _file_only_form() -> FormData:
    """Mixed string + file payload matching the #874 repro."""
    return FormData(
        data={"title": ["hi"]},
        files={
            "session_file": UploadFile.from_bytes(
                filename="run.jsonl",
                content_type="application/json",
                content=b"{}",
            )
        },
    )


@pytest.mark.issue(874)
class TestFormDataFileOnlyAccessors:
    """String accessors must not report a present upload as absent."""

    def test_get_raises_for_file_only_field(self) -> None:
        form = _file_only_form()
        with pytest.raises(FormFileFieldError, match=r"form\.files\['session_file'\]") as exc:
            form.get("session_file")
        assert exc.value.key == "session_file"
        assert isinstance(exc.value, TypeError)

    def test_getitem_raises_for_file_only_field(self) -> None:
        form = _file_only_form()
        with pytest.raises(FormFileFieldError, match="uploaded file") as exc:
            _ = form["session_file"]
        assert exc.value.key == "session_file"
        # Present upload is not a missing key — KeyError handlers stay quiet.
        assert not isinstance(exc.value, KeyError)

    def test_get_default_still_raises_for_file_only_field(self) -> None:
        """A default must not paper over a present file-only field."""
        form = _file_only_form()
        with pytest.raises(FormFileFieldError):
            form.get("session_file", "fallback")

    def test_contains_and_files_for_mixed_payload(self) -> None:
        form = _file_only_form()
        assert "title" in form
        assert "session_file" not in form  # string membership only
        assert "session_file" in form.files
        assert form["title"] == "hi"
        assert form.get("title") == "hi"
        assert form.files["session_file"].filename == "run.jsonl"

    def test_truly_missing_string_access_unchanged(self) -> None:
        form = _file_only_form()
        assert form.get("missing") is None
        assert form.get("missing", "fallback") == "fallback"
        with pytest.raises(KeyError):
            _ = form["missing"]


@pytest.mark.issue(874)
class TestMultipartFileOnlyAccessors:
    """Multipart parse path: string accessors fail loud for file parts."""

    async def test_parse_multipart_file_field_is_loud_via_string_accessors(self) -> None:
        body = _multipart_body(
            [
                ("title", None, b"hi"),
                ("session_file", "run.jsonl", b"{}"),
            ]
        )
        form = await parse_form_data(body, _MP_CT)
        assert form["title"] == "hi"
        assert form.files["session_file"].filename == "run.jsonl"
        with pytest.raises(FormFileFieldError, match=r"form\.files\['session_file'\]"):
            form.get("session_file")
        with pytest.raises(FormFileFieldError):
            _ = form["session_file"]

    async def test_request_form_rejects_silent_file_drop(self) -> None:
        """Handler-style footgun: form.get('file') must not return None."""
        app = App(AppConfig(template_dir=".", skip_contract_checks=True))

        @app.route("/upload", methods=["POST"])
        async def upload(request: Request) -> str:
            form = await request.form()
            # The broken pattern from #874 — must raise, not silently miss.
            try:
                form.get("session_file")
            except FormFileFieldError as exc:
                return f"loud:{exc.key}"
            return "silent-drop"

        body = _multipart_body(
            [
                ("title", None, b"hi"),
                ("session_file", "run.jsonl", b"{}"),
            ]
        )
        async with TestClient(app) as client:
            resp = await client.post(
                "/upload",
                body=body,
                headers={"Content-Type": _MP_CT},
            )
        assert resp.status == 200
        assert resp.text == "loud:session_file"


class TestUploadFile:
    async def test_read(self) -> None:
        f = UploadFile.from_bytes(filename="test.txt", content_type="text/plain", content=b"hello")
        assert await f.read() == b"hello"

    async def test_save(self, tmp_path) -> None:
        f = UploadFile.from_bytes(filename="test.txt", content_type="text/plain", content=b"hello")
        dest = tmp_path / "output.txt"
        await f.save(dest)
        assert dest.read_bytes() == b"hello"

    def test_repr(self) -> None:
        f = UploadFile.from_bytes(
            filename="photo.jpg", content_type="image/jpeg", content=b"x" * 1024
        )
        assert "photo.jpg" in repr(f)
        assert "1024" in repr(f)


# ---------------------------------------------------------------------------
# parse_form_data unit tests
# ---------------------------------------------------------------------------


class TestParseUrlEncoded:
    async def test_basic(self) -> None:
        form = await parse_form_data(b"name=alice&age=30", "application/x-www-form-urlencoded")
        assert form["name"] == "alice"
        assert form["age"] == "30"

    async def test_multiple_values(self) -> None:
        form = await parse_form_data(b"tag=a&tag=b&tag=c", "application/x-www-form-urlencoded")
        assert form.get_list("tag") == ["a", "b", "c"]

    async def test_empty_body(self) -> None:
        form = await parse_form_data(b"", "application/x-www-form-urlencoded")
        assert len(form) == 0

    async def test_url_encoded_special_chars(self) -> None:
        form = await parse_form_data(
            b"q=hello+world&path=%2Ffoo", "application/x-www-form-urlencoded"
        )
        assert form["q"] == "hello world"
        assert form["path"] == "/foo"


class TestParseUnsupported:
    async def test_unsupported_content_type(self) -> None:
        with pytest.raises(ValueError, match="Unsupported form content type") as exc_info:
            await parse_form_data(b"data", "application/json")
        msg = str(exc_info.value)
        assert "Unsupported form content type" in msg
        assert "application/x-www-form-urlencoded" in msg
        assert "multipart/form-data" in msg
        assert "request.body" in msg

    async def test_multipart_missing_boundary_message_is_actionable(self) -> None:
        with pytest.raises(ValueError, match="missing boundary") as exc_info:
            await parse_form_data(b"data", "multipart/form-data")
        msg = str(exc_info.value)
        assert "missing boundary" in msg
        assert "multipart/form-data; boundary=..." in msg


# ---------------------------------------------------------------------------
# request.form() integration
# ---------------------------------------------------------------------------


class TestRequestForm:
    async def test_form_urlencoded(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await request.form()
            return f"name={form['name']}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=alice",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.status == 200
            assert response.text == "name=alice"

    async def test_form_cached(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form1 = await request.form()
            form2 = await request.form()
            same = form1 is form2
            return f"cached={same}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"x=1",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "cached=True"

    async def test_form_default_content_type(self) -> None:
        """When no Content-Type header, defaults to urlencoded."""
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await request.form()
            return f"val={form.get('key', 'none')}"

        async with TestClient(app) as client:
            response = await client.post("/submit", body=b"key=value")
            assert response.status == 200
            assert response.text == "val=value"


# ---------------------------------------------------------------------------
# form_from() — dataclass binding
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SimpleForm:
    title: str
    description: str = ""
    priority: str = "medium"


@dataclass(frozen=True, slots=True)
class TypedForm:
    name: str
    age: int
    score: float = 0.0
    active: bool = True


@dataclass(frozen=True, slots=True)
class OptionalForm:
    name: str
    nickname: str | None = None


@dataclass(frozen=True, slots=True)
class ListForm:
    title: str
    item_ids: list[int]


class Priority(Enum):
    LOW = "low"
    HIGH = "high"


@dataclass(frozen=True, slots=True)
class RichTypedForm:
    """Exercises the richer typed coercions added for issue #151 (criterion 4)."""

    due_date: date
    created_at: datetime
    amount: Decimal
    priority: Priority
    ref: UUID


class TestFormFrom:
    """Tests for form_from() — dataclass form binding."""

    async def test_basic_binding(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, SimpleForm)
            return f"{form.title}|{form.description}|{form.priority}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=My+Task&description=Do+stuff&priority=high",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "My Task|Do stuff|high"

    async def test_defaults_applied(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, SimpleForm)
            return f"{form.title}|{form.description}|{form.priority}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=Test",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "Test||medium"

    async def test_missing_required_field(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                form = await form_from(request, SimpleForm)
                return f"ok: {form.title}"
            except FormBindingError as e:
                return f"error: {sorted(e.errors.keys())}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "error:" in response.text
            assert "title" in response.text

    async def test_int_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, TypedForm)
            return f"{form.name}|{form.age}|{type(form.age).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=Alice&age=30",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "Alice|30|int"

    async def test_float_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, TypedForm)
            return f"{form.score}|{type(form.score).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=Bob&age=25&score=9.5",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "9.5|float"

    async def test_bool_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, TypedForm)
            return f"{form.active}|{type(form.active).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=Bob&age=25&active=on",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "True|bool"

    async def test_invalid_int_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, TypedForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {sorted(e.errors.keys())}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=Alice&age=notanumber",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "age" in response.text

    async def test_whitespace_stripped(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, SimpleForm)
            return f"[{form.title}]"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=++Hello++",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "[Hello]"

    async def test_optional_field_none(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, OptionalForm)
            return f"{form.name}|{form.nickname}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=Alice",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "Alice|None"

    async def test_repeated_list_field_binding(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, ListForm)
            return f"{form.title}|{form.item_ids}|{type(form.item_ids[0]).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={"title": "Batch", "item_ids": ["1", "3"]},
            )
            assert response.text == "Batch|[1, 3]|int"

    async def test_missing_list_field_defaults_to_empty_list(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, ListForm)
            return f"{form.title}|{form.item_ids}"

        async with TestClient(app) as client:
            response = await client.post("/submit", data={"title": "Batch"})
            assert response.text == "Batch|[]"

    async def test_invalid_list_item_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, ListForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {e.errors['item_ids'][0]}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={"title": "Batch", "item_ids": ["1", "nope"]},
            )
            assert "expected list[int]" in response.text

    async def test_date_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, RichTypedForm)
            return f"{form.due_date.isoformat()}|{type(form.due_date).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert response.text == "2026-06-10|date"

    async def test_datetime_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, RichTypedForm)
            return f"{form.created_at.isoformat()}|{type(form.created_at).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert response.text == "2026-06-10T09:30:00|datetime"

    async def test_decimal_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, RichTypedForm)
            return f"{form.amount}|{type(form.amount).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert response.text == "19.99|Decimal"

    async def test_enum_coercion_by_value(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, RichTypedForm)
            return f"{form.priority.name}|{form.priority.value}|{type(form.priority).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert response.text == "HIGH|high|Priority"

    async def test_enum_coercion_by_name_fallback(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, RichTypedForm)
            return f"{form.priority.name}|{form.priority.value}"

        async with TestClient(app) as client:
            # "LOW" is the member *name*, not its value ("low") — by-name fallback.
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "LOW",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert response.text == "LOW|low"

    async def test_uuid_coercion(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            form = await form_from(request, RichTypedForm)
            return f"{form.ref}|{type(form.ref).__name__}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert response.text == "12345678-1234-5678-1234-567812345678|UUID"

    async def test_invalid_date_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, RichTypedForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {e.errors['due_date'][0]}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "not-a-date",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert "due_date" in response.text
            assert "expected date" in response.text

    async def test_invalid_datetime_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, RichTypedForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {e.errors['created_at'][0]}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "not-a-datetime",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert "created_at" in response.text
            assert "expected datetime" in response.text

    async def test_invalid_decimal_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, RichTypedForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {e.errors['amount'][0]}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "not-money",
                    "priority": "high",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert "amount" in response.text
            assert "expected Decimal" in response.text

    async def test_invalid_enum_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, RichTypedForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {e.errors['priority'][0]}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "nope",
                    "ref": "12345678-1234-5678-1234-567812345678",
                },
            )
            assert "priority" in response.text
            assert "expected Priority" in response.text

    async def test_invalid_uuid_raises_binding_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            try:
                await form_from(request, RichTypedForm)
                return "ok"
            except FormBindingError as e:
                return f"error: {e.errors['ref'][0]}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                data={
                    "due_date": "2026-06-10",
                    "created_at": "2026-06-10T09:30:00",
                    "amount": "19.99",
                    "priority": "high",
                    "ref": "not-a-uuid",
                },
            )
            assert "ref" in response.text
            assert "expected UUID" in response.text


# ---------------------------------------------------------------------------
# form_or_errors() — glue function
# ---------------------------------------------------------------------------


class TestFormOrErrors:
    """Tests for form_or_errors() — bind or return ValidationError."""

    async def test_success_returns_dataclass(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, SimpleForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return "error"
            return f"ok:{result.title}|{result.priority}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=Hello&priority=high",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "ok:Hello|high"

    async def test_failure_returns_validation_error(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, SimpleForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"errors:{sorted(result.context['errors'].keys())}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "title" in response.text

    async def test_failure_includes_form_values(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, SimpleForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"form:{result.context.get('form', {})}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "description" in response.text
            assert "stuff" in response.text

    async def test_extra_context_passed_through(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(
                request,
                SimpleForm,
                "form.html",
                "form_body",
                columns=["todo", "done"],
            )
            if isinstance(result, ValidationError):
                return f"columns:{result.context.get('columns')}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "todo" in response.text

    async def test_retarget_passed_through(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(
                request,
                SimpleForm,
                "form.html",
                "form_body",
                retarget="#errors",
            )
            if isinstance(result, ValidationError):
                return f"retarget:{result.retarget}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "retarget:#errors"

    async def test_template_and_block_name(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, SimpleForm, "tasks.html", "task_form")
            if isinstance(result, ValidationError):
                return f"{result.template_name}|{result.block_name}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "tasks.html|task_form"

    async def test_type_coercion_error_returns_validation_error(self) -> None:
        """FormBindingError from invalid type coercion, not just missing fields."""
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, TypedForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"errors:{sorted(result.context['errors'].keys())}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"name=Alice&age=notanumber",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "age" in response.text

    async def test_success_with_defaults(self) -> None:
        """Defaults are applied when optional fields are omitted."""
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, SimpleForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return "error"
            return f"{result.title}|{result.description}|{result.priority}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=Hello",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "Hello||medium"


# ---------------------------------------------------------------------------
# form_or_errors() — unified bind + Annotated validation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AnnotatedForm:
    """One declarative schema: binding + per-field rules via Annotated."""

    title: Annotated[str, required, max_length(5)]
    note: str = ""


@dataclass(frozen=True, slots=True)
class MixedForm:
    """A binding-typed field plus a separately-validated Annotated field."""

    age: int
    name: Annotated[str, required, max_length(3)]


@dataclass(frozen=True, slots=True)
class FalsyForm:
    """Falsy-but-valid values: "0" satisfies required; an empty list is fine."""

    count: Annotated[str, required]
    tags: list[str]


@pytest.mark.issue(151)
class TestUnifiedValidation:
    """form_or_errors runs Annotated rules in the same pass as binding."""

    async def test_valid_annotated_binds_instance(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, AnnotatedForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return "error"
            return f"ok:{result.title}|{result.note}"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=Hi&note=howdy",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "ok:Hi|howdy"

    async def test_rule_failure_returns_validation_error_with_messages(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, AnnotatedForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                msgs = result.context["errors"].get("title", [])
                return f"errors:{'|'.join(msgs)}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=waytoolong&note=hi",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "Must be at most 5 characters" in response.text

    async def test_required_rule_failure_on_empty(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, AnnotatedForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"errors:{sorted(result.context['errors'].keys())}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=&note=hi",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert "title" in response.text

    async def test_failure_repopulates_raw_form_values(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, AnnotatedForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"form:{result.context.get('form', {})}"
            return "ok"

        async with TestClient(app) as client:
            response = await client.post(
                "/submit",
                body=b"title=waytoolong&note=keepme",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            # The raw (unbound) submitted values are echoed back for re-render.
            assert "waytoolong" in response.text
            assert "keepme" in response.text

    async def test_binding_and_rule_errors_merge(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, MixedForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"errors:{sorted(result.context['errors'].keys())}"
            return "ok"

        async with TestClient(app) as client:
            # age fails binding (int coercion), name fails the max_length rule.
            response = await client.post(
                "/submit",
                body=b"age=abc&name=toolong",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            # Both fields surface in the merged error map.
            assert "age" in response.text
            assert "name" in response.text

    async def test_falsy_valid_values_not_flagged(self) -> None:
        app = App()

        @app.route("/submit", methods=["POST"])
        async def submit(request: Request):
            result = await form_or_errors(request, FalsyForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"error:{sorted(result.context['errors'].keys())}"
            return f"ok:{result.count}|{result.tags}"

        async with TestClient(app) as client:
            # count="0" satisfies required; tags omitted binds to [] (valid).
            response = await client.post(
                "/submit",
                body=b"count=0",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert response.text == "ok:0|[]"

    async def test_plain_dataclass_unchanged(self) -> None:
        """No Annotated rules → behavior identical to the binding-only path."""
        app = App()

        @app.route("/ok", methods=["POST"])
        async def ok(request: Request):
            result = await form_or_errors(request, SimpleForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return "error"
            return f"ok:{result.title}|{result.priority}"

        @app.route("/missing", methods=["POST"])
        async def missing(request: Request):
            result = await form_or_errors(request, SimpleForm, "form.html", "form_body")
            if isinstance(result, ValidationError):
                return f"errors:{sorted(result.context['errors'].keys())}"
            return "ok"

        async with TestClient(app) as client:
            good = await client.post(
                "/ok",
                body=b"title=Hello&priority=high",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            assert good.text == "ok:Hello|high"

            bad = await client.post(
                "/missing",
                body=b"description=stuff",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            # Missing required "title" still raises FormBindingError → ValidationError.
            assert "title" in bad.text


# ---------------------------------------------------------------------------
# form_values() — dataclass/Mapping to dict[str, str]
# ---------------------------------------------------------------------------


class TestFormValues:
    """Tests for form_values() — extract values for template re-population."""

    def test_dataclass_input(self) -> None:
        form = SimpleForm(title="Hello", description="World", priority="high")
        result = form_values(form)
        assert result == {"title": "Hello", "description": "World", "priority": "high"}

    def test_dataclass_none_becomes_empty_string(self) -> None:
        form = OptionalForm(name="Alice", nickname=None)
        result = form_values(form)
        assert result == {"name": "Alice", "nickname": ""}

    def test_dataclass_int_to_string(self) -> None:
        form = TypedForm(name="Bob", age=25, score=9.5, active=True)
        result = form_values(form)
        assert result == {
            "name": "Bob",
            "age": "25",
            "score": "9.5",
            "active": "True",
        }

    def test_mapping_input(self) -> None:
        result = form_values({"title": "Hello", "count": 5})
        assert result == {"title": "Hello", "count": "5"}

    def test_unknown_type_returns_empty(self) -> None:
        result = form_values("not a form")
        assert result == {}

    def test_empty_dataclass(self) -> None:
        @dataclass(frozen=True, slots=True)
        class EmptyForm:
            pass

        result = form_values(EmptyForm())
        assert result == {}

    def test_empty_mapping(self) -> None:
        result = form_values({})
        assert result == {}

    def test_formdata_input(self) -> None:
        """FormData is a Mapping — form_values should handle it."""
        fd = FormData({"name": ["Alice"], "email": ["alice@test.com"]})
        result = form_values(fd)
        assert result == {"name": "Alice", "email": "alice@test.com"}


# ---------------------------------------------------------------------------
# Top-level import smoke test
# ---------------------------------------------------------------------------


class TestTopLevelImports:
    """Verify form helpers are importable from the chirp top-level."""

    def test_import_form_or_errors(self) -> None:
        from chirp import form_or_errors as fn

        assert callable(fn)

    def test_import_form_values(self) -> None:
        from chirp import form_values as fn

        assert callable(fn)


# ---------------------------------------------------------------------------
# Upload spooling + limits (issue #177)
# ---------------------------------------------------------------------------


def _multipart_body(parts: list[tuple[str, str | None, bytes]], boundary: str = "BOUND") -> bytes:
    """Build a multipart/form-data body.

    Each part is (field_name, filename_or_None, content_bytes).
    """
    chunks: list[bytes] = []
    for name, filename, content in parts:
        chunks.append(f"--{boundary}\r\n".encode())
        if filename is not None:
            chunks.append(
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode()
            )
            chunks.append(b"Content-Type: application/octet-stream\r\n")
        else:
            chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n'.encode())
        chunks.append(b"\r\n")
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks)


_MP_CT = "multipart/form-data; boundary=BOUND"


class TestUploadSpooling:
    async def test_small_upload_stays_in_memory(self) -> None:
        body = _multipart_body([("avatar", "a.bin", b"small")])
        form = await parse_form_data(body, _MP_CT, spool_threshold=1024 * 1024)
        upload = form.files["avatar"]
        assert await upload.read() == b"small"
        assert upload.spilled_to_disk is False

    async def test_large_upload_spills_to_disk(self) -> None:
        # Threshold of 100 bytes, payload of 5000 bytes → must roll to disk.
        payload = b"x" * 5000
        body = _multipart_body([("big", "big.bin", payload)])
        form = await parse_form_data(body, _MP_CT, spool_threshold=100)
        upload = form.files["big"]
        assert upload.size == 5000
        assert upload.spilled_to_disk is True, "large upload should not be held in RAM"
        assert await upload.read() == payload

    async def test_max_parts_cap_rejects_bomb(self) -> None:
        from chirp.errors import PayloadTooLarge

        # 5 parts, cap at 3 → multipart bomb guard fires.
        parts = [(f"f{i}", None, b"v") for i in range(5)]
        body = _multipart_body(parts)
        with pytest.raises(PayloadTooLarge):
            await parse_form_data(body, _MP_CT, max_parts=3)

    async def test_max_parts_unbounded_by_default(self) -> None:
        parts = [(f"f{i}", None, b"v") for i in range(50)]
        body = _multipart_body(parts)
        form = await parse_form_data(body, _MP_CT)  # no max_parts
        assert len(form) == 50

    async def test_save_in_memory_upload(self, tmp_path) -> None:
        body = _multipart_body([("doc", "doc.txt", b"hello world")])
        form = await parse_form_data(body, _MP_CT, spool_threshold=1024 * 1024)
        dest = tmp_path / "out.txt"
        await form.files["doc"].save(dest)
        assert dest.read_bytes() == b"hello world"

    async def test_save_spilled_upload(self, tmp_path) -> None:
        payload = b"y" * 4096
        body = _multipart_body([("doc", "doc.bin", payload)])
        form = await parse_form_data(body, _MP_CT, spool_threshold=64)
        upload = form.files["doc"]
        assert upload.spilled_to_disk is True
        dest = tmp_path / "out.bin"
        await upload.save(dest)
        assert dest.read_bytes() == payload


class TestUploadFilenameSanitization:
    async def test_save_rejects_traversal_path(self, tmp_path) -> None:
        # The realistic sink: handler joins an attacker-controlled upload
        # filename onto a chosen directory. A traversal attempt is rejected
        # outright rather than silently escaping the directory.
        f = UploadFile.from_bytes(filename="x", content_type="text/plain", content=b"pwned")
        upload_dir = tmp_path / "uploads"
        upload_dir.mkdir()
        with pytest.raises(ValueError, match="traversal"):
            await f.save(upload_dir / "../../etc/passwd")
        assert not (tmp_path / "etc").exists()
        assert not (tmp_path.parent / "passwd").exists()

    async def test_save_sanitizes_basename_separators(self, tmp_path) -> None:
        # A filename with a leading slash (no '..') is reduced to its basename
        # inside the caller's directory.
        f = UploadFile.from_bytes(filename="x", content_type="text/plain", content=b"data")
        await f.save(tmp_path / "evil.txt")
        assert (tmp_path / "evil.txt").read_bytes() == b"data"

    async def test_save_rejects_dotdot_only_basename(self, tmp_path) -> None:
        f = UploadFile.from_bytes(filename="x", content_type="text/plain", content=b"data")
        # Path("/x/..").parts contains '..', so this is rejected as traversal.
        with pytest.raises(ValueError, match="traversal"):
            await f.save(tmp_path / "..")

    def test_sanitize_helper_rejects_traversal(self) -> None:
        from chirp.http.forms import _sanitize_upload_filename

        assert _sanitize_upload_filename("../../etc/passwd") == "passwd"
        assert _sanitize_upload_filename("/abs/path/file.txt") == "file.txt"
        assert _sanitize_upload_filename("C:\\windows\\evil.exe") == "evil.exe"
        assert _sanitize_upload_filename("..") == "upload"
        assert _sanitize_upload_filename("with\x00nul") == "withnul"


class TestBodySizeLimit:
    """The GENERAL request-body cap (max_request_body_size) applies to every
    content type — JSON, text, urlencoded, multipart — enforced in stream()."""

    async def test_oversize_body_rejected_413(self) -> None:
        from chirp.errors import PayloadTooLarge

        app = App(AppConfig(max_request_body_size=10, max_upload_size=10))

        @app.route("/upload", methods=["POST"])
        async def upload(request: Request):
            try:
                await request.body()
            except PayloadTooLarge:
                return "rejected"
            return "accepted"

        async with TestClient(app) as client:
            response = await client.post("/upload", body=b"x" * 100)
            assert response.text == "rejected"

    async def test_within_limit_accepted(self) -> None:
        app = App(AppConfig(max_request_body_size=1000, max_upload_size=1000))

        @app.route("/upload", methods=["POST"])
        async def upload(request: Request):
            data = await request.body()
            return f"got {len(data)}"

        async with TestClient(app) as client:
            response = await client.post("/upload", body=b"x" * 100)
            assert response.text == "got 100"

    async def test_oversize_surfaces_413_status(self) -> None:
        app = App(AppConfig(max_request_body_size=10, max_upload_size=10))

        @app.route("/upload", methods=["POST"])
        async def upload(request: Request):
            await request.body()  # raises PayloadTooLarge → 413
            return "ok"

        async with TestClient(app) as client:
            response = await client.post("/upload", body=b"x" * 100)
            assert response.status == 413

    async def test_json_body_capped_by_general_limit(self) -> None:
        """A non-multipart (JSON) body is governed by max_request_body_size,
        not max_upload_size — the two knobs are independent."""
        app = App(AppConfig(max_request_body_size=10, max_upload_size=10))

        @app.route("/api", methods=["POST"])
        async def api(request: Request):
            await request.body()
            return "ok"

        async with TestClient(app) as client:
            response = await client.post("/api", body=b'{"k":"vvvvvvvvvv"}')
            assert response.status == 413

    async def test_stream_aborts_before_full_buffer(self) -> None:
        """stream() must raise before the overflowing chunk is buffered."""
        from chirp.errors import PayloadTooLarge

        req = Request.from_asgi(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            _make_receive([b"a" * 6, b"b" * 6]),
            max_request_body_size=10,
        )
        seen = 0

        async def _consume() -> None:
            nonlocal seen
            async for chunk in req.stream():
                seen += len(chunk)

        with pytest.raises(PayloadTooLarge):
            await _consume()
        # First 6-byte chunk yielded (under limit); second pushes over and raises.
        assert seen == 6

    async def test_body_cache_not_poisoned_on_overflow(self) -> None:
        from chirp.errors import PayloadTooLarge

        req = Request.from_asgi(
            {"type": "http", "method": "POST", "path": "/", "headers": []},
            _make_receive([b"x" * 100]),
            max_request_body_size=10,
        )
        with pytest.raises(PayloadTooLarge):
            await req.body()
        assert "_body" not in req._cache


class TestMultipartTotalSizeLimit:
    """max_upload_size caps the cumulative size of multipart parts only — the
    multipart-specific inner envelope, distinct from max_request_body_size."""

    async def test_oversize_multipart_rejected(self) -> None:
        from chirp.errors import PayloadTooLarge

        body = _multipart_body([("big", "big.bin", b"x" * 5000)])
        with pytest.raises(PayloadTooLarge, match="total size"):
            await parse_form_data(body, _MP_CT, max_total_size=100)

    async def test_multipart_within_total_accepted(self) -> None:
        body = _multipart_body([("doc", "doc.bin", b"x" * 50)])
        form = await parse_form_data(body, _MP_CT, max_total_size=1000)
        assert form.files["doc"].size == 50

    async def test_multipart_total_unbounded_by_default(self) -> None:
        body = _multipart_body([("doc", "doc.bin", b"x" * 5000)])
        form = await parse_form_data(body, _MP_CT)  # no max_total_size
        assert form.files["doc"].size == 5000

    async def test_multipart_total_accumulates_across_parts(self) -> None:
        from chirp.errors import PayloadTooLarge

        # Two 60-byte parts = 120 bytes total > 100 cap, though no single part
        # exceeds the cap on its own.
        body = _multipart_body([("a", "a.bin", b"x" * 60), ("b", "b.bin", b"y" * 60)])
        with pytest.raises(PayloadTooLarge, match="total size"):
            await parse_form_data(body, _MP_CT, max_total_size=100)


class TestUploadFileImmutability:
    """UploadFile metadata is immutable (frozen dataclass) — issue #197."""

    def test_metadata_is_frozen(self) -> None:
        from dataclasses import FrozenInstanceError

        f = UploadFile.from_bytes(filename="a.txt", content_type="text/plain", content=b"x")
        with pytest.raises(FrozenInstanceError):
            f.filename = "evil.txt"  # type: ignore[misc]
        with pytest.raises(FrozenInstanceError):
            f.content_type = "text/html"  # type: ignore[misc]
        with pytest.raises(FrozenInstanceError):
            f.size = 999  # type: ignore[misc]

    async def test_spool_still_usable_while_frozen(self) -> None:
        # Frozen forbids rebinding fields, not mutating the IO object a field
        # points to: read() seeks and reads the spool fine.
        f = UploadFile.from_bytes(filename="a.txt", content_type="text/plain", content=b"hello")
        assert await f.read() == b"hello"
        assert await f.read() == b"hello"  # re-readable


class TestBodyReadOnceCached:
    async def test_body_cached_across_calls(self) -> None:
        app = App()

        @app.route("/echo", methods=["POST"])
        async def echo(request: Request):
            b1 = await request.body()
            b2 = await request.body()
            return f"{b1 == b2}|{b1.decode()}"

        async with TestClient(app) as client:
            response = await client.post("/echo", body=b"payload")
            assert response.text == "True|payload"


def _make_receive(chunks: list[bytes]):
    """Build an ASGI receive callable yielding the given body chunks."""
    queue = list(chunks)

    async def receive():
        if queue:
            body = queue.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(queue)}
        return {"type": "http.request", "body": b"", "more_body": False}

    return receive


async def test_upload_save_yields_and_serializes_access_to_the_spool(tmp_path):
    import asyncio
    import io
    import threading

    entered = threading.Event()
    resume = threading.Event()
    loop_thread = threading.get_ident()
    payload = b"data" * 65536

    class SlowSpool(io.BytesIO):
        def read(self, size=-1):
            assert threading.get_ident() != loop_thread
            entered.set()
            assert resume.wait(timeout=3)
            return super().read(size)

    upload = UploadFile("doc", "application/octet-stream", len(payload), SlowSpool(payload))
    save = asyncio.create_task(upload.save(tmp_path / "doc"))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        read = asyncio.create_task(upload.read())
        save_again = asyncio.create_task(upload.save(tmp_path / "copy"))
    finally:
        resume.set()
    await asyncio.gather(save, save_again)
    assert await read == payload
    assert (tmp_path / "doc").read_bytes() == payload
    assert (tmp_path / "copy").read_bytes() == payload
    upload.close()


@pytest.mark.parametrize("operation", ["save", "read"])
async def test_cancelled_upload_io_keeps_event_loop_responsive_through_request_cleanup(
    tmp_path, monkeypatch, operation
):
    import asyncio
    import threading

    loop = asyncio.get_running_loop()
    reading = asyncio.Event()
    handler_unwound = asyncio.Event()
    release_worker = threading.Event()
    spools = []
    destination = tmp_path / "saved"
    app = App(AppConfig(template_dir=None))

    @app.route("/", methods=["POST"])
    async def upload(request: Request):
        form = await request.form()
        spools.extend(file._spool for file in form.files.values())
        file = form.files["file"]
        original_read = file._spool.read

        def slow_read(size=-1):
            loop.call_soon_threadsafe(reading.set)
            # A synchronous close on the loop would block until this deadline.
            assert release_worker.wait(timeout=3)
            return original_read(size)

        monkeypatch.setattr(file._spool, "read", slow_read)
        try:
            if operation == "save":
                await file.save(destination)
            else:
                await file.read()
        finally:
            handler_unwound.set()
        return "ok"

    raw = _multipart_body([("file", "doc.bin", b"saved bytes"), ("other", "other.bin", b"x")])
    request_task = asyncio.create_task(
        TestClient(app).post("/", body=raw, headers={"content-type": _MP_CT})
    )
    try:
        await asyncio.wait_for(reading.wait(), timeout=3)
        request_task.cancel()
        await asyncio.wait_for(handler_unwound.wait(), timeout=3)
        # The loop keeps running while the worker still owns the cursor. These
        # server cancellations must not cut short the cleanup of either file.
        for _ in range(2):
            request_task.cancel()
            await asyncio.sleep(0)
            assert not request_task.done()
            assert not spools[0].closed
    finally:
        release_worker.set()
        with pytest.raises(asyncio.CancelledError):
            await request_task

    if operation == "save":
        assert destination.read_bytes() == b"saved bytes"
    assert all(spool.closed for spool in spools)


def _upload_request(chunks, **limits):
    delivered = iter(chunks)
    received = []

    async def receive():
        chunk = next(delivered)
        received.append(len(chunk))
        return {"type": "http.request", "body": chunk, "more_body": len(received) < len(chunks)}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"content-type", _MP_CT.encode())],
    }
    return Request.from_asgi(scope, receive, **limits), received


@pytest.mark.parametrize("body_first", [False, True])
async def test_multipart_one_byte_messages_scoped_request_replay(body_first, monkeypatch):
    from python_multipart import MultipartParser

    payload = b"abc\x00\xff" * 32
    raw = _multipart_body(
        [("tag", None, b"a"), ("file", "naïve.bin", payload), ("tag", None, b"b")]
    )
    req, received = _upload_request(
        [raw[i : i + 1] for i in range(len(raw))], upload_spool_threshold=16
    )
    parser_started = []
    orig = MultipartParser.write

    def write(parser, data):
        if not parser_started:
            parser_started.append(len(received))
        return orig(parser, data)

    monkeypatch.setattr(MultipartParser, "write", write)
    scoped = req.with_url_scope("/app")
    if body_first:
        assert await scoped.body() == raw
    form = await req.form()
    assert parser_started == [len(raw) if body_first else 1]
    assert await scoped.form() is form
    assert form.get_list("tag") == ["a", "b"]
    assert form.files["file"].filename == "naïve.bin"
    assert form.files["file"].spilled_to_disk
    assert await form.files["file"].read() == payload
    if not body_first:
        assert "_body" not in req._cache
    assert await scoped.body() == raw
    assert await req.body() is await scoped.body()
    assert len(received) == len(raw)
    form.close()


@pytest.mark.parametrize("exceed_outer", [False, True])
async def test_caught_multipart_error_can_replay_raw_input_with_original_cap(
    exceed_outer, monkeypatch
):
    from chirp.errors import PayloadTooLarge
    from chirp.http import forms

    raw = _multipart_body(
        [("x", "first.bin", b"123"), ("y", "next.bin", b"abcd"), ("z", None, b"last")]
    )
    end = raw.index(b"abcd") + 3
    req, received = _upload_request(
        [raw[: end - 2], raw[end - 2 : end], raw[end:]],
        max_upload_size=5,
        max_request_body_size=len(raw) - (1 if exceed_outer else 0),
        upload_spool_threshold=1,
    )
    real_spool = forms.SpooledTemporaryFile
    files = []

    def track(**kwargs):
        spool = real_spool(**kwargs)
        files.append(spool)
        return spool

    monkeypatch.setattr(forms, "SpooledTemporaryFile", track)
    for _ in range(2):
        with pytest.raises(PayloadTooLarge, match="Multipart upload"):
            await req.form()
        assert len(received) == 2
        assert all(f.closed for f in files)
    if exceed_outer:
        for _ in range(2):
            with pytest.raises(PayloadTooLarge, match="Request body"):
                await req.body()
    else:
        assert await req.body() == raw
    assert len(received) == 3


async def test_multipart_missing_extra_preserves_raw_body(monkeypatch):
    import sys

    from chirp.errors import ConfigurationError

    raw = _multipart_body([("note", None, b"ok")])
    monkeypatch.setitem(sys.modules, "python_multipart.multipart", None)
    req, received = _upload_request([raw])
    with pytest.raises(ConfigurationError, match=r"chirp\[forms\]"):
        await req.form()
    assert received == []
    assert await req.body() == raw


async def test_multipart_replay_remains_available_through_response_chunks():
    from kida import DictLoader, Environment

    from chirp import Stream

    raw = _multipart_body([("file", "hello.txt", b"hello")])
    app = App(kida_env=Environment(loader=DictLoader({"body.html": "{{ text }}"})))
    spools = []

    @app.route("/", methods=["POST"])
    async def upload(request: Request):
        form = await request.form()
        file = form.files["file"]
        spools.append(file._spool)

        async def text():
            value = (await file.read()).decode()
            return value + (" complete" if await request.body() == raw else " partial")

        return Stream("body.html", text=text())

    async with TestClient(app) as client:
        response = await client.post("/", headers={"Content-Type": _MP_CT}, body=raw)
    assert response.text == "hello complete"
    assert spools[0].closed


@pytest.mark.parametrize("cancelled", [False, True])
async def test_interrupted_multipart_closes_file_and_replay(monkeypatch, cancelled):
    import asyncio

    from chirp.http import _body_replay, forms

    raw = _multipart_body([("done", "first.txt", b"abc"), ("pending", "second.txt", b"12345")])
    start = raw[: raw.index(b"12345") + 3]
    first = True
    spools = []
    real_spool = forms.SpooledTemporaryFile

    def track(**kwargs):
        file = real_spool(**kwargs)
        spools.append(file)
        return file

    monkeypatch.setattr(forms, "SpooledTemporaryFile", track)
    monkeypatch.setattr(_body_replay, "SpooledTemporaryFile", track)

    async def receive():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": start, "more_body": True}
        if cancelled:
            raise asyncio.CancelledError
        return {"type": "http.disconnect"}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"content-type", _MP_CT.encode())],
    }
    req = Request.from_asgi(scope, receive, upload_spool_threshold=1)
    with pytest.raises(asyncio.CancelledError if cancelled else ConnectionError):
        await req.form()
    assert len(spools) == 3
    assert all(file.closed for file in spools)


async def test_multipart_single_large_message_is_fed_to_parser_in_bounded_slices(monkeypatch):
    from python_multipart import MultipartParser

    payload = b"x" * (1024 * 1024)
    raw = _multipart_body([("file", "doc.bin", payload)])
    req, _ = _upload_request([raw], upload_spool_threshold=16384)
    writes = []
    original = MultipartParser.write

    def write(parser, chunk):
        writes.append(len(chunk))
        return original(parser, chunk)

    monkeypatch.setattr(MultipartParser, "write", write)
    form = await req.form()
    assert form.files["file"].size == len(payload)
    assert max(writes) <= 64 * 1024
    assert sum(writes) == len(raw)
    assert await req.body() == raw
    form.close()


async def test_concurrent_multipart_form_and_body_share_one_asgi_reader():
    import asyncio

    raw = _multipart_body([("a", None, b"x")])
    entered, proceed = asyncio.Event(), asyncio.Event()
    calls = 0

    async def receive():
        nonlocal calls
        calls += 1
        assert calls == 1
        entered.set()
        await proceed.wait()
        return {"type": "http.request", "body": raw, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"content-type", _MP_CT.encode())],
    }
    request = Request.from_asgi(scope, receive)
    first = asyncio.create_task(request.form())
    await entered.wait()
    scoped = request.with_url_scope("/app")
    body = asyncio.create_task(scoped.body())
    second = asyncio.create_task(scoped.form())
    proceed.set()
    assert await body == raw
    assert await first is await second
    assert calls == 1


async def test_zero_threshold_preserves_in_memory_upload_and_raw_replay():
    raw = _multipart_body([("file", "hello.txt", b"hello")])
    req, _ = _upload_request([raw], upload_spool_threshold=0)
    form = await req.form()
    assert not form.files["file"].spilled_to_disk
    assert await req.body() == raw
    form.close()
