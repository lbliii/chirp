"""Exercise the same ASGI routes the native shell opens."""

import csv
import io
import re
from pathlib import Path

import pytest
from chirp_desktop.cli import read_project

from chirp.testing import TestClient
from prototypes.csv_inspector.inspector import BUNDLE_ID, Editor, allow_close, create_app

HX = {"HX-Request": "true", "HX-Target": "workspace"}


def version(html: str) -> str:
    found = re.search('name="version" value="([a-f0-9]+)"', html)
    assert found is not None
    return found[1]


async def upload(client: TestClient, contents: bytes):
    body = (
        b'--file\r\nContent-Disposition: form-data; name="csv"; filename="rows.csv"\r\n'
        b"Content-Type: text/csv\r\n\r\n" + contents + b"\r\n--file--\r\n"
    )
    return await client.post(
        "/import", headers={"Content-Type": "multipart/form-data; boundary=file"}, body=body
    )


async def test_correct_and_export_from_browser():
    async with TestClient(create_app()) as client:
        document = await upload(client, b'\xef\xbb\xbfItem,Count\r\n"Map, coast",1\r\n"<tag>"\r\n')
        assert document.status == 200
        fragment = await client.get("/?filter=issues", headers=HX)
        assert "<!doctype" not in fragment.text
        assert "Map, coast" not in fragment.text
        assert "Expected 2 fields, found 1" in fragment.text
        assert "&lt;tag&gt;" in fragment.text
        blocked = await client.post("/export", data={"version": version(fragment.text)})
        assert blocked.status == 422
        saved = await client.post(
            "/rows/3", data={"version": version(fragment.text), "cell": ["<tag>", "2"]}, headers=HX
        )
        assert saved.status == 200
        assert "Saved row 3." in saved.text
        stale = await client.post(
            "/rows/3", data={"version": version(fragment.text), "cell": ["X", "Y"]}
        )
        assert stale.status == 409
        response = await client.post("/export", data={"version": version(saved.text)})
        assert response.status == 200
        assert "attachment" in response.header("content-disposition")
        assert list(csv.reader(io.StringIO(response.text))) == [
            ["Item", "Count"],
            ["Map, coast", "1"],
            ["<tag>", "2"],
        ]


async def test_native_save_receives_complete_csv_and_handles_cancel():
    calls = []

    def cancel(data):
        calls.append(data)
        return False

    async with TestClient(create_app(save_csv=cancel)) as client:
        document = await upload(client, b'Item,Note\r\nAtlas,"first\nsecond"\r\n')
        response = await client.post(
            "/export", data={"version": version(document.text)}, headers=HX
        )
        assert response.status == 200
        assert "Export canceled." in response.text
        assert calls == [b'Item,Note\r\nAtlas,"first\nsecond"\r\n']


@pytest.mark.parametrize("bad", [b"", b"item,\xff", b'"unclosed', b"item,\n"])
async def test_invalid_import_keeps_current_file(bad):
    async with TestClient(create_app()) as client:
        response = await client.post("/sample")
        previous = version(response.text)
        failure = await upload(client, bad)
        assert failure.status == 422
        assert version(failure.text) == previous
        assert 'role="alert"' in failure.text


async def test_extra_fields_are_preserved_until_user_removes_them():
    async with TestClient(create_app()) as client:
        first = await upload(client, b"Item,Note\nAtlas,Ed,extra\n")
        editor = await client.get("/?edit=2", headers=HX)
        assert "Extra field 3" in editor.text
        assert ">\nextra</textarea>" in editor.text
        fixed = await client.post(
            "/rows/2", data={"version": version(first.text), "cell": ["Atlas", "Ed, extra", ""]}
        )
        exported = await client.post("/export", data={"version": version(fixed.text)})
        assert exported.text == 'Item,Note\r\nAtlas,"Ed, extra"\r\n'


async def test_assets_are_served_by_the_app():
    async with TestClient(create_app()) as client:
        html = (await client.get("/")).text
        assets = re.findall(r'<(?:script|link)[^>]+(?:src|href)="([^"]+)"', html)
        assert len(assets) >= 3
        for asset in assets:
            assert asset.startswith("/")
            response = await client.get(asset)
            assert response.status == 200
            assert response.body


async def test_accepted_csv_stays_reimportable_at_size_limit():
    # Raw LF input fits. The three normalised CRLF bytes over budget must
    # be detected before this document can replace the current one.
    line = b"x" * 4094 + b"\n"
    nearing_limit = b"A\n" + line * 511 + b"x" * 4091 + b"\n"
    async with TestClient(create_app()) as client:
        loaded = await upload(client, nearing_limit)
        assert loaded.status == 200
        exported = await client.post("/export", data={"version": version(loaded.text)})
        assert len(exported.body) == 2 * 1024 * 1024
        reopened = await upload(client, exported.body)
        assert reopened.status == 200
        too_big = await upload(client, b"A\n" + line * 512)
        assert too_big.status == 422
        assert "exported CSV would exceed 2 MiB" in too_big.text
        assert version(too_big.text) == version(reopened.text)
        oversized_edit = await client.post(
            "/rows/513", data={"version": version(reopened.text), "cell": "x" * 4092}
        )
        assert oversized_edit.status == 422
        assert version(oversized_edit.text) == version(reopened.text)


async def test_edit_preserves_untouched_multiline_cell_as_the_browser_submits_it():
    async with TestClient(create_app()) as client:
        document = await upload(client, b'A,B\r\n"\nfirst\rsecond\r\nthird",old\r\n')
        editor = await client.get("/?edit=2", headers=HX)
        # HTML consumes exactly one initial LF from a textarea. The second
        # LF here is the original first character of the user's cell.
        assert 'rows="2">\n\nfirst' in editor.text
        updated = await client.post(
            "/rows/2",
            data={
                "version": version(document.text),
                "cell": ["\r\nfirst\r\nsecond\r\nthird", "new"],
            },
        )
        response = await client.post("/export", data={"version": version(updated.text)})
        assert response.body == b'A,B\r\n"\nfirst\rsecond\r\nthird",new\r\n'


def test_bundle_id_matches_the_perch_project() -> None:
    project = read_project(Path(__file__).resolve().parent)
    assert project.bundle_id == BUNDLE_ID
    assert project.single_instance is True


@pytest.mark.issue(1107)
async def test_unexported_edit_vetoes_close_until_export() -> None:
    editor = Editor()
    async with TestClient(create_app(editor=editor)) as client:
        loaded = await upload(client, b"Item,Count\r\nTea,1\r\n")
        assert loaded.status == 200
        assert editor.dirty is False
        assert allow_close(editor) is True
        saved = await client.post(
            "/rows/2",
            data={"version": version(loaded.text), "cell": ["Tea", "2"]},
            headers=HX,
        )
        assert saved.status == 200
        assert editor.dirty is True
        assert allow_close(editor) is False
        exported = await client.post("/export", data={"version": version(saved.text)})
        assert exported.status == 200
        assert editor.dirty is False
        assert allow_close(editor) is True


async def test_cancelled_native_save_keeps_the_close_veto() -> None:
    editor = Editor()

    def cancel(_data: bytes) -> bool:
        return False

    async with TestClient(create_app(save_csv=cancel, editor=editor)) as client:
        loaded = await upload(client, b"Item,Count\r\nTea,1\r\n")
        saved = await client.post(
            "/rows/2",
            data={"version": version(loaded.text), "cell": ["Tea", "2"]},
            headers=HX,
        )
        assert saved.status == 200
        canceled = await client.post("/export", data={"version": version(saved.text)})
        assert "Export canceled." in canceled.text
        assert editor.dirty is True
        assert allow_close(editor) is False
