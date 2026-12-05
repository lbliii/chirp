"""HTTP and SSE tests for the reactive tasks example."""

import asyncio
import re
from urllib.parse import parse_qs, urlsplit

from chirp.contracts import check_hypermedia_surface
from chirp.testing import TestClient

_PARTIAL_HEADERS = {"HX-Request-Type": "partial", "Accept": "text/html"}
_SEED_TASK = "Try the reactive demo"


def _connection_url(html: str) -> str:
    match = re.search(r'hx-sse:connect="(/events\?origin=[^"]+)"', html)
    assert match is not None
    return match[1]


def _origin(url: str) -> str:
    return parse_qs(urlsplit(url).query)["origin"][0]


def _assert_mutation_fragment(html: str, *, count: int) -> None:
    assert "<ul>" in html
    assert "<html>" not in html
    assert re.search(r'<[^>]+id="task_count"[^>]+hx-swap-oob="[^"]+"[^>]*>', html)
    assert f'<span class="badge">{count}</span>' in html
    assert re.search(r'<[^>]+id="last_update"[^>]+hx-swap-oob="[^"]+"[^>]*>', html)
    assert re.search(r"\b\d{2}:\d{2}:\d{2}\b", html)


async def test_board_uses_managed_htmx_and_page_scoped_origins(example_app) -> None:
    async with TestClient(example_app.app) as client:
        first = await client.get("/")
        second = await client.get("/")

    assert first.status == second.status == 200
    html = first.text
    assert "<h1>Reactive Tasks</h1>" in html
    assert html.count('data-chirp="htmx"') == 1
    for path in ("htmx.min.js", "ext/htmx-2-compat.min.js", "ext/hx-sse.min.js"):
        assert html.count(f"https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/{path}") == 1
    assert "htmx-ext-sse" not in html
    assert "hx-headers:inherited:append=" in html
    assert 'hx-sse:close="close"' in html
    first_origin = _origin(_connection_url(html))
    assert first_origin != _origin(_connection_url(second.text))
    assert re.search(rf'"X-Board-Origin"\s*:\s*"{re.escape(first_origin)}"', html, re.I)
    for target in ("task_list", "task_count", "presence_count", "last_update"):
        assert html.count(f'id="{target}"') == 1
    assert 'hx-target="#task_list"' in html
    assert 'hx-post="/tasks"' in html
    assert 'hx-post="/tasks/1/toggle"' in html
    assert 'hx-delete="/tasks/1"' in html
    assert _SEED_TASK in html
    assert '<span class="badge">3</span>' in html


def test_reactive_contract_metadata_is_clean(example_app) -> None:
    result = check_hypermedia_surface(example_app.app)

    assert result.errors == []
    assert result.warnings == []


async def test_mutations_return_list_and_out_of_band_updates(example_app) -> None:
    async with TestClient(example_app.app) as client:
        page = await client.get("/")
        headers = {**_PARTIAL_HEADERS, "X-Board-Origin": _origin(_connection_url(page.text))}

        added = await client.post("/tasks", data={"title": "New task"}, headers=headers)
        assert added.status == 200
        _assert_mutation_fragment(added.text, count=4)
        assert "New task" in added.text

        toggled = await client.post("/tasks/1/toggle", headers=headers)
        assert toggled.status == 200
        _assert_mutation_fragment(toggled.text, count=4)
        assert f'<span class="done">{_SEED_TASK}</span>' in toggled.text
        assert "undo" in toggled.text

        deleted = await client.delete("/tasks/1", headers=headers)
        assert deleted.status == 200
        _assert_mutation_fragment(deleted.text, count=3)
        assert _SEED_TASK not in deleted.text


async def test_add_empty_title_returns_inline_validation(example_app) -> None:
    async with TestClient(example_app.app) as client:
        page = await client.get("/")
        headers = {**_PARTIAL_HEADERS, "X-Board-Origin": _origin(_connection_url(page.text))}
        events_before = example_app.bus.emitted_count
        response = await client.post("/tasks", data={"title": "  "}, headers=headers)

    assert response.status == 422
    assert '<p class="error">Title is required</p>' in response.text
    assert _SEED_TASK in response.text
    assert "<html>" not in response.text
    assert "hx-swap-oob" not in response.text
    assert example_app.bus.emitted_count == events_before


async def test_only_peer_receives_targeted_task_updates(example_app) -> None:
    bus = example_app.bus

    async def wait_for_subscribers(count: int) -> None:
        async with asyncio.timeout(2):
            while bus.subscriber_count != count:
                await asyncio.sleep(0.001)

    async with TestClient(example_app.app) as client:
        first = _connection_url((await client.get("/")).text)
        second = _connection_url((await client.get("/")).text)
        async with asyncio.TaskGroup() as streams:
            initiator = streams.create_task(client.sse(first, request_type="partial"))
            try:
                await wait_for_subscribers(1)
                peer = streams.create_task(client.sse(second, request_type="partial"))
                await wait_for_subscribers(2)
                assert {connection.session_id for connection in bus.presence("board")} == {
                    _origin(first),
                    _origin(second),
                }
                response = await client.post(
                    "/tasks",
                    headers={**_PARTIAL_HEADERS, "X-Board-Origin": _origin(first)},
                    data={"title": "Pushed via SSE"},
                )
                assert response.status == 200
                assert "Pushed via SSE" in response.text
            finally:
                bus.close("board")

    targets = ("task_list", "task_count", "last_update")
    for stream in (initiator.result(), peer.result()):
        assert stream.status == 200
        assert stream.headers["content-type"] == "text/event-stream"
        assert {event.event for event in stream.events} == {None, "close"}
        assert stream.events[-1].event == "close"
    for target in targets:
        assert all(
            f'hx-target="#{target}"' not in event.data for event in initiator.result().events
        )
    pushed = {
        match[1]: event.data
        for event in peer.result().events
        if (match := re.match(r'<hx-partial hx-target="#([^"]+)"', event.data))
    }
    assert set(targets) <= pushed.keys()
    for target in targets:
        assert pushed[target].endswith("</hx-partial>")
    assert "Pushed via SSE" in pushed["task_list"]
    assert '<span class="badge">4</span>' in pushed["task_count"]
    assert re.search(r"\b\d{2}:\d{2}:\d{2}\b", pushed["last_update"])
    assert bus.subscriber_count == 0
    assert not bus.presence("board")


async def test_disconnect_removes_board_presence(example_app) -> None:
    async with TestClient(example_app.app) as client:
        url = _connection_url((await client.get("/")).text)
        result = await client.sse(url, request_type="partial", max_events=1)

    assert result.status == 200
    first = result.events[0]
    assert first.event is None
    assert first.data.startswith('<hx-partial hx-target="#presence_count"')
    assert "1 viewing" in first.data
    assert first.data.endswith("</hx-partial>")
    assert example_app.bus.subscriber_count == 0
    assert not example_app.bus.presence("board")
