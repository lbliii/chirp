"""HTTP proof for Chirp-managed htmx and the isolated rollback app."""

from pathlib import Path

from chirp.contracts import check_hypermedia_surface
from chirp.testing import TestClient

from .app import rollback_app

_TEMPLATE = Path(__file__).parent / "templates" / "counter.html"


async def test_default_serves_the_managed_bundle(example_app) -> None:
    assert "<script" not in _TEMPLATE.read_text()
    async with TestClient(example_app) as client:
        response = await client.get("/")
        assert response.status == 200
        assert "https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js" in response.text
        assert response.text.count('data-chirp="htmx"') == 1
        assert 'hx-post="/increment"' in response.text
        assert (await client.get("/baseline")).status == 404


async def test_increment_returns_a_fragment_for_hx_request(example_app) -> None:
    async with TestClient(example_app) as client:
        headers = {"HX-Request": "true", "HX-Request-Type": "partial"}
        first = await client.post("/increment", headers=headers)
        assert first.status == 200
        assert '<div id="counter">' in first.text
        assert "<html>" not in first.text
        assert 'data-chirp="htmx"' not in first.text

        second = await client.post("/increment", headers=headers)
        assert '<div class="count">2</div>' in second.text


async def test_rollback_page_uses_the_pinned_legacy_client_and_sse_extension() -> None:
    async with TestClient(rollback_app) as client:
        response = await client.get("/baseline")
    assert response.status == 200, response.text
    assert response.text.count("htmx.org@2.0.10/dist/htmx.min.js") == 1
    assert "htmx.org@4." not in response.text
    assert "htmx-ext-sse@2.2.2/sse.js" in response.text
    assert 'hx-ext="sse"' in response.text
    assert 'sse-close="close"' in response.text


async def test_rollback_sse_event_names_match_legacy_listeners() -> None:
    async with TestClient(rollback_app) as client:
        result = await client.sse("/baseline/events", max_events=3)
    assert result.status == 200
    assert [event.event for event in result.events] == ["message", "close"]
    assert 'id="sse-connected"' in result.events[0].data


def test_managed_contract_recognizes_provisioning(example_app) -> None:
    issues = check_hypermedia_surface(example_app).issues
    assert all(issue.category != "htmx_provisioned" for issue in issues)
