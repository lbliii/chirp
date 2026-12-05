"""Exercise the reactive board with two tabs and the pinned htmx release."""

import re
from collections import Counter
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import Locator, Page, Request, expect
from pounce.testing import TestServer

_TIMEOUT_MS = 15_000
_TITLE = "Verify live task updates"
_DRAFT = "My unfinished task"
_TASK_TARGETS = {"#task_list", "#task_count", "#last_update"}

_OBSERVE_BOARD = """title => {
    window.boardUpdates = [];
    window.sseTargets = [];
    window.peerLeft = false;
    document.addEventListener('htmx:sse:after:message', event => {
        const payload = document.createElement('template');
        payload.innerHTML = event.detail.message.data;
        for (const partial of payload.content.querySelectorAll('hx-partial[hx-target]')) {
            const target = partial.getAttribute('hx-target');
            window.sseTargets.push(target);
            if (target === '#presence_count' && partial.textContent.trim() === '1 viewing') {
                window.peerLeft = true;
            }
        }
    });
    const list = document.querySelector('#task_list');
    new MutationObserver(records => {
        for (const {addedNodes} of records) {
            for (const node of addedNodes) {
                if (node.nodeName !== 'UL') continue;
                const task = [...node.querySelectorAll('li span')].find(
                    entry => entry.textContent === title);
                window.boardUpdates.push(task?.classList.contains('done') ? 'done' : 'open');
            }
        }
    }).observe(list, {childList: true});
}"""


@pytest.fixture
def board_url(example_app) -> Iterator[str]:
    with TestServer(
        example_app.app, compression=False, worker_mode=example_app.config.worker_mode
    ) as server:
        yield server.url


def _open_board(page: Page, url: str) -> list[Request]:
    requests: list[Request] = []

    def record_stream(request: Request) -> None:
        if request.url.partition("?")[0] == f"{url}/events":
            requests.append(request)

    page.on("request", record_stream)
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, url, assets)
    response = page.goto(url, timeout=_TIMEOUT_MS)
    assert response is not None
    assert response.ok
    assert page.evaluate("window.htmx.version") == HTMX_GA
    assert sorted(loaded) == sorted(assets)
    assert not unexpected
    return requests


def _expect_board(page: Page, count: int) -> None:
    expect(page.locator("#task_list li")).to_have_count(count, timeout=_TIMEOUT_MS)
    expect(page.locator("#task_count")).to_have_text(str(count), timeout=_TIMEOUT_MS)
    expect(page.locator("#last_update")).to_have_text(re.compile(r"^\d{2}:\d{2}:\d{2}$"))


def _expect_peer_draft(draft: Locator) -> None:
    expect(draft).to_have_value(_DRAFT)
    assert draft.evaluate(
        """input => [input === window.draftInput, document.activeElement === input,
                      input.selectionStart, input.selectionEnd]"""
    ) == [True, True, 3, 13]


def test_mutations_update_each_tab_once_and_keep_peer_draft(board_url: str, browser) -> None:
    with browser.new_context() as context:
        author = context.new_page()
        peer = context.new_page()
        author_streams = _open_board(author, board_url)
        expect(author.locator("#presence_count")).to_have_text("1 viewing", timeout=_TIMEOUT_MS)
        peer_streams = _open_board(peer, board_url)
        for page in (author, peer):
            expect(page.locator("#presence_count")).to_have_text("2 viewing", timeout=_TIMEOUT_MS)
            expect(page.locator("#last_update")).to_have_text("")
            page.evaluate(_OBSERVE_BOARD, _TITLE)

        author_origin = parse_qs(urlsplit(author_streams[0].url).query)["origin"][0]
        peer_origin = parse_qs(urlsplit(peer_streams[0].url).query)["origin"][0]
        assert author_origin != peer_origin

        draft = peer.locator("#new-task")
        draft.fill(_DRAFT)
        draft.evaluate(
            "input => { window.draftInput = input; input.focus(); input.setSelectionRange(3, 13); }"
        )

        author.locator("#new-task").fill(_TITLE)
        with author.expect_response(
            lambda response: (
                response.url == f"{board_url}/tasks" and response.request.method == "POST"
            )
        ) as add_response:
            author.get_by_role("button", name="Add", exact=True).click()
        assert add_response.value.ok
        assert add_response.value.request.headers.get("x-board-origin") == author_origin
        for page in (author, peer):
            _expect_board(page, 4)
            expect(page.get_by_text(_TITLE, exact=True)).to_be_visible()
        assert (
            author.locator("#last_update").inner_text() == peer.locator("#last_update").inner_text()
        )

        _expect_peer_draft(draft)

        author_row = author.locator("#task_list li").filter(has_text=_TITLE)
        peer_row = peer.locator("#task_list li").filter(has_text=_TITLE)
        with author.expect_response(
            lambda response: response.url.endswith("/toggle") and response.request.method == "POST"
        ) as toggle_response:
            author_row.get_by_role("button", name="done", exact=True).click()
        assert toggle_response.value.ok
        assert toggle_response.value.request.headers.get("x-board-origin") == author_origin
        for row in (author_row, peer_row):
            expect(row.get_by_role("button", name="undo", exact=True)).to_be_visible(
                timeout=_TIMEOUT_MS
            )

        _expect_peer_draft(draft)
        peer.wait_for_function(
            """targets => targets.every(target =>
                window.sseTargets.filter(observed => observed === target).length >= 2)""",
            arg=sorted(_TASK_TARGETS),
            timeout=_TIMEOUT_MS,
        )
        assert peer.evaluate("window.boardUpdates") == ["open", "done"]
        peer_targets = Counter(peer.evaluate("window.sseTargets"))
        assert {target: peer_targets[target] for target in _TASK_TARGETS} == dict.fromkeys(
            _TASK_TARGETS, 2
        )

        peer.close()
        # The same stream delivers the disconnect update after both task events.
        author.wait_for_function("window.peerLeft", timeout=_TIMEOUT_MS)
        expect(author.locator("#presence_count")).to_have_text("1 viewing")
        assert author.evaluate("window.boardUpdates") == ["open", "done"]
        assert _TASK_TARGETS.isdisjoint(author.evaluate("window.sseTargets"))
        for streams in (author_streams, peer_streams):
            assert len(streams) == 1
            assert streams[0].method == "GET"
            assert streams[0].headers["hx-request-type"] == "partial"
