"""Exercise the real counter adapter across repeated htmx 4 fragment swaps."""

from collections.abc import Iterator

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import Page, Request, expect

_OBSERVE_LIFECYCLE = """(() => {
    window.counterLifecycle = [];
    for (const phase of ['mount', 'unmount', 'error']) {
        document.addEventListener('chirp:island:' + phase, ({detail}) => {
            if (detail.name === 'counter') {
                window.counterLifecycle.push([phase, detail.element, detail.element.isConnected]);
            }
        });
    }
})();"""


@pytest.fixture
def page(browser) -> Iterator[Page]:
    with browser.new_context() as context:
        yield context.new_page()


def test_counter_unmounts_and_mounts_once_per_swap(page: Page, example_browser_url: str) -> None:
    url = example_browser_url
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, url, assets)
    widget_headers: list[dict[str, str]] = []
    adapter_requests: list[str] = []
    page_errors: list[str] = []

    def record_requests(request: Request) -> None:
        if request.url == f"{url}/widget":
            widget_headers.append(request.headers)
        if request.url == f"{url}/static/counter.js":
            adapter_requests.append(request.method)

    page.on("request", record_requests)
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.add_init_script(_OBSERVE_LIFECYCLE)
    page.goto(url, wait_until="load")
    cdp = page.context.new_cdp_session(page)
    assert page.evaluate("window.htmx.version") == HTMX_GA
    assert sorted(loaded) == sorted(assets)

    root = page.locator("#counter-root")
    value = root.locator("#counter-value")
    increment = root.get_by_role("button", name="Click to increment")
    expect(root).to_have_count(0)
    page.get_by_role("button", name="Load widget").click()

    for cycle in range(4):
        expect(root).to_have_count(1)
        expect(increment).to_be_enabled()
        expect(value).to_have_text("0")
        assert len(widget_headers) == cycle + 1
        button = cdp.send(
            "Runtime.evaluate", {"expression": "document.querySelector('#counter-root button')"}
        )
        listeners = cdp.send(
            "DOMDebugger.getEventListeners", {"objectId": button["result"]["objectId"]}
        )
        assert [listener["type"] for listener in listeners["listeners"]] == ["click"]
        for count in (1, 2):
            increment.click()
            expect(value).to_have_text(str(count))

        if cycle < 3:
            old_root = root.element_handle()
            assert old_root is not None
            page.get_by_role("button", name="Reload (unmount + remount)").click()
            page.wait_for_function("oldRoot => !oldRoot.isConnected", arg=old_root)
            assert (
                old_root.evaluate(
                    """oldRoot => {
                    oldRoot.querySelector('button').click();
                    return oldRoot.querySelector('#counter-value').textContent;
                }"""
                )
                == "2"
            )

    assert page.evaluate(
        """window.counterLifecycle.map(([phase, element, connected], index, events) => [
            phase,
            connected,
            phase === 'unmount' ? element === events[index - 1][1] : element.isConnected,
        ])"""
    ) == [
        ["mount", True, False],
        ["unmount", True, True],
        ["mount", True, False],
        ["unmount", True, True],
        ["mount", True, False],
        ["unmount", True, True],
        ["mount", True, True],
    ]
    assert len(widget_headers) == 4
    assert all(headers["hx-request-type"] == "partial" for headers in widget_headers)
    assert adapter_requests == ["GET"]
    assert not unexpected
    assert not page_errors
