"""Real-browser DevTools proof across htmx 2, htmx 4, and compatibility mode."""

from __future__ import annotations

import contextlib
import hashlib
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("playwright")

pytestmark = pytest.mark.issue(542)

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

_EXAMPLE_DIR = Path(__file__).parent
_REPO_ROOT = _EXAMPLE_DIR.parents[2]
_TIMEOUT_MS = 20_000
_GA_VERSION = "4.0.2"
_BETA_VERSION = "4.0.0-beta5"
_GA_CDN = f"https://cdn.jsdelivr.net/npm/htmx.org@{_GA_VERSION}/"
_GA_ASSET_DIGESTS = {
    "dist/htmx.min.js": "fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd",
    "dist/ext/htmx-2-compat.min.js": "e98eff067af00002b0cd8b37c73e42f8d6a7266df3d3aa4c2874234430db2bf6",
    "dist/ext/hx-sse.min.js": "650d88a96a017a50ca0e16ffcf8663ca9ebd12a7e2e73ab22086540e5924ce5f",
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def _serve_app(app_name: str, *, htmx_version: str = _GA_VERSION) -> Iterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    runner = (
        "import sys; sys.argv = ['app.py']; import app as _a; "
        f"_a.{app_name}.run(host='127.0.0.1', port={port})"
    )
    env = {
        **os.environ,
        "CHIRP_ENV": "production",
        "CHIRP_SECRET_KEY": "devtools-browser-proof-not-for-production",
        "PYTHONPATH": str(_REPO_ROOT / "src"),
        "CHIRP_DEVTOOLS_HTMX_VERSION": htmx_version,
    }
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", runner],
        cwd=str(_EXAMPLE_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 40
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"server exited early code={proc.returncode}")
            try:
                with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310, RUF100 -- fixed loopback URL
                    if response.status == 200:
                        break
            except (
                urllib.error.URLError,
                ConnectionError,
                OSError,
            ):
                time.sleep(0.25)
        else:
            raise RuntimeError("server did not come up")
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    with _serve_app("app") as url:
        yield url


@pytest.fixture(scope="module")
def preview_base_url() -> Iterator[str]:
    with _serve_app("preview_app", htmx_version=_BETA_VERSION) as url:
        yield url


@pytest.fixture(scope="module")
def ga_base_url() -> Iterator[str]:
    with _serve_app("preview_app") as url:
        yield url


@pytest.fixture(scope="module")
def ga_assets() -> dict[str, bytes]:
    fixture_dir = _EXAMPLE_DIR / "browser_assets" / _GA_VERSION
    assets = {}
    for name, expected_sha256 in _GA_ASSET_DIGESTS.items():
        payload = (fixture_dir / name).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == expected_sha256, name
        assets[_GA_CDN + name] = payload
    return assets


@pytest.fixture(scope="module")
def signal_preview_base_url() -> Iterator[str]:
    with _serve_app("signal_preview_app", htmx_version=_BETA_VERSION) as url:
        yield url


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch(headless=True)
        except PlaywrightError as exc:
            pytest.skip(f"Chromium not installed for Playwright: {exc}")
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.fixture(scope="module", params=[_BETA_VERSION, _GA_VERSION])
def managed_runtime(request) -> tuple[str, str]:
    version = request.param
    fixture = "ga_base_url" if version == _GA_VERSION else "preview_base_url"
    return request.getfixturevalue(fixture), version


def _route_ga_assets(
    page: Page, base_url: str, assets: dict[str, bytes]
) -> tuple[list[str], list[str]]:
    loaded: list[str] = []
    unexpected: list[str] = []

    def handle(route) -> None:
        url = route.request.url
        if url.startswith(base_url + "/"):
            route.continue_()
        elif url in assets:
            loaded.append(url)
            route.fulfill(body=assets[url], content_type="text/javascript")
        else:
            unexpected.append(url)
            route.abort()

    page.route("**/*", handle)
    return loaded, unexpected


def _exercise(page: Page, url: str) -> None:
    page.goto(url, wait_until="load", timeout=_TIMEOUT_MS)
    page.wait_for_function(
        """() => !!window.htmx && !!window.ChirpHtmxDebug &&
          window.__islandCounts?.mount === 1 &&
          document.querySelector('#safe-target-probe')?.getAttribute('hx-target') === 'this'""",
        timeout=_TIMEOUT_MS,
    )
    config_key = "transitions" if "/v4" in url else "globalViewTransitions"
    assert page.evaluate("key => window.htmx.config[key]", config_key) is True

    page.locator("#swap-button").click()
    try:
        page.wait_for_function(
            """() => {
              const state = window.ChirpHtmxDebug.getState();
              return document.querySelector('#result')?.textContent === 'Swapped' &&
                document.querySelector('#counter')?.textContent.includes('1') &&
                window.__islandCounts?.mount === 2 && window.__islandCounts?.unmount === 1 &&
                state.records.some(record => record.path.includes('/swap') && record.status === 200);
            }""",
            timeout=_TIMEOUT_MS,
        )
    except PlaywrightTimeoutError as exc:
        state = page.evaluate(
            """() => ({
              result: document.querySelector('#result')?.outerHTML,
              counter: document.querySelector('#counter')?.outerHTML,
              state: window.ChirpHtmxDebug.getState(),
            })"""
        )
        raise AssertionError(f"success path did not settle: {state}") from exc

    success = page.evaluate(
        """() => {
          const state = window.ChirpHtmxDebug.getState();
          return {
            records: state.records.filter(record => record.path.includes('/swap')),
            oob: state.oobRecords.slice(),
            history: state.historyEvents.slice(),
          };
        }"""
    )
    assert len(success["records"]) == 1, success
    assert page.evaluate("() => window.__islandCounts") == {"mount": 2, "unmount": 1}
    record = success["records"][0]
    assert record["source"] == "<button>#swap-button"
    assert record["target"] == "#result"
    assert record["method"] == "POST"
    assert record["status"] == 200
    assert record["renderIntent"] == "fragment"
    assert record["swap"] == "outerHTML"
    assert any(name.lower().startswith("hx-") for name in record["requestHeaders"])
    assert record["timing"]["config"] <= record["timing"]["response"]
    assert record["timing"]["config"] <= record["timing"]["afterSwap"]
    assert len(success["oob"]) == 1, success
    assert success["oob"][0]["target"] == "#counter"
    page.wait_for_function(
        "() => window.ChirpHtmxDebug.getState().historyEvents.some(event => event.kind === 'push')",
        timeout=_TIMEOUT_MS,
    )
    history = page.evaluate("() => window.ChirpHtmxDebug.getState().historyEvents.slice()")
    assert len([event for event in history if event["kind"] == "push"]) == 1

    page.locator("#inspect-button").click()
    page.wait_for_function(
        """() => {
          const metadata = document.querySelector('#metadata');
          const records = window.ChirpHtmxDebug.getState().records;
          return metadata?.dataset.targetId === 'metadata' &&
            metadata?.dataset.trigger === 'inspect-button' &&
            records.some(record => record.path.includes('/inspect') && record.status === 200);
        }""",
        timeout=_TIMEOUT_MS,
    )
    metadata = page.locator("#metadata")
    inspect_records = page.evaluate(
        """() => window.ChirpHtmxDebug.getState().records
          .filter(record => record.path.includes('/inspect'))"""
    )
    assert len(inspect_records) == 1, inspect_records
    headers = {name.lower(): value for name, value in inspect_records[0]["requestHeaders"].items()}
    assert metadata.get_attribute("data-target-id") == "metadata"
    assert metadata.get_attribute("data-trigger") == "inspect-button"
    if "/v4" in url:
        assert metadata.get_attribute("data-target-raw") == "div#metadata"
        assert metadata.get_attribute("data-source-raw") == "button#inspect-button"
        assert metadata.get_attribute("data-source-id") == "inspect-button"
        assert metadata.get_attribute("data-source-tag") == "button"
        assert metadata.get_attribute("data-trigger-name") == ""
        assert metadata.get_attribute("data-request-type") == "partial"
        assert metadata.get_attribute("data-accept") == "text/html"
        assert headers["hx-target"] == "div#metadata"
        assert headers["hx-source"] == "button#inspect-button"
        assert headers["hx-request-type"] == "partial"
        assert headers["accept"] == "text/html"
    else:
        assert metadata.get_attribute("data-target-raw") == "metadata"
        assert metadata.get_attribute("data-source-raw") == ""
        assert metadata.get_attribute("data-source-id") == ""
        assert metadata.get_attribute("data-trigger-name") == "inspect-action"
        assert metadata.get_attribute("data-request-type") == ""
        assert headers["hx-target"] == "metadata"
        assert headers["hx-trigger"] == "inspect-button"

    page.locator("#failure-button").click()
    page.wait_for_function(
        """() => window.ChirpHtmxDebug.getState().records.some(
          record => record.path.includes('/failure') && record.status === 503
        )""",
        timeout=_TIMEOUT_MS,
    )
    failure = page.evaluate(
        """() => {
          const state = window.ChirpHtmxDebug.getState();
          return {
            records: state.records.filter(record => record.path.includes('/failure')),
            errors: state.errors.slice(),
          };
        }"""
    )
    assert len(failure["records"]) == 1, failure
    assert failure["records"][0]["failed"] is True
    assert [error["title"] for error in failure["errors"]].count("Response Error") == 1

    page.evaluate(
        """() => {
          for (const message of [
            'Network connection failed',
            'Request timeout exceeded',
            'Target selector was not found',
            'DOM swap failed',
          ]) {
            document.dispatchEvent(new CustomEvent('htmx:error', {
              detail: {ctx: {request: {action: '/synthetic-error'}}, error: new Error(message)},
            }));
          }
        }"""
    )
    synthetic_titles = page.evaluate(
        """() => window.ChirpHtmxDebug.getState().errors
          .filter(error => error.body.includes('/synthetic-error'))
          .map(error => error.title)"""
    )
    assert sorted(synthetic_titles) == [
        "Network Error",
        "Swap Error",
        "Target Not Found",
        "Timeout",
    ]


@pytest.mark.parametrize("path", ["/", "/v4", "/v4-compat"])
def test_devtools_records_one_success_and_failure_per_action(
    base_url: str, browser, path: str
) -> None:
    page = browser.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    try:
        _exercise(page, base_url + path)
        assert not page_errors, page_errors
    finally:
        page.close()


def test_managed_htmx_402_partial_sse_and_diagnostics(
    ga_base_url: str,
    ga_assets: dict[str, bytes],
    browser,
) -> None:
    page = browser.new_page()
    page.set_default_timeout(_TIMEOUT_MS)
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))

    loaded_assets, unexpected_urls = _route_ga_assets(page, ga_base_url, ga_assets)
    page.add_init_script(
        """window.__sseStates = [];
        document.addEventListener('DOMContentLoaded', () => {
          window.__sseFeedBeforeSwap = document.querySelector('#sse-feed');
        });
        document.addEventListener('htmx:sse:close', event => {
          if (event.target.id === 'sse-source') window.__sseCloseReason = event.detail.reason;
        });
        for (const state of ['connected', 'disconnected']) {
          document.addEventListener('chirp:sse:' + state, event => {
            window.__sseStates.push([event.target.id, state]);
          });
        }"""
    )
    try:
        response = page.goto(ga_base_url + "/", wait_until="load")
        assert response is not None
        assert response.status == 200
        assert sorted(loaded_assets) == sorted(ga_assets)
        compatibility = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
        assert compatibility["configuredTier"] == "4-preview"
        assert compatibility["configuredVersion"] == compatibility["liveVersion"] == _GA_VERSION
        assert compatibility["compatibilityState"] == "matched", compatibility
        assert compatibility["roleCounts"] == {"core": 1, "compat": 1, "sse": 1}

        page.evaluate(
            """() => {
              window.__shellBeforeSwap = document.querySelector('#shell');
              window.__buttonBeforeSwap = document.querySelector('#preview-swap');
              window.__resultBeforeSwap = document.querySelector('#result');
            }"""
        )
        with page.expect_response(lambda response: response.url == ga_base_url + "/swap") as swap:
            page.locator("#preview-swap").click()
        assert swap.value.status == 200
        assert swap.value.headers["x-chirp-render-intent"] == "fragment"
        page.wait_for_function(
            """() => document.querySelector('#result').textContent === 'Swapped' &&
              window.ChirpHtmxDebug.getState().records.some(record =>
                record.path === '/swap' && record.status === 200 && record.target === '#result')"""
        )
        assert page.evaluate(
            """() => window.__shellBeforeSwap === document.querySelector('#shell') &&
              window.__buttonBeforeSwap === document.querySelector('#preview-swap') &&
              window.__resultBeforeSwap !== document.querySelector('#result')"""
        )

        page.locator("#sse-feed-two").wait_for()
        assert page.locator("#sse-feed li").all_text_contents() == ["feed one", "feed two"]
        assert page.evaluate(
            "() => window.__sseFeedBeforeSwap === document.querySelector('#sse-feed')"
        )
        page.wait_for_function(
            """() => document.querySelector('#sse-hold-source').dataset.sseState === 'connected' &&
              document.querySelector('#sse-source').dataset.sseState === 'disconnected' &&
              window.__sseCloseReason === 'message'"""
        )
        states = page.evaluate("() => window.__sseStates")
        assert ["sse-source", "connected"] in states
        assert ["sse-source", "disconnected"] in states

        page.keyboard.press("Control+Shift+d")
        page.wait_for_function(
            """() => {
              const connections = window.ChirpHtmxDebug.getState().sseConnections;
              return connections.some(conn => conn.url === '/events/hold' && conn.readyState === 1) &&
                connections.some(conn => conn.url === '/events' && conn.readyState === 2);
            }"""
        )

        # Mixed releases can keep the right core version and exactly one of each role.
        page.evaluate(
            """() => {
              const extension = document.querySelector('[data-chirp-htmx-extension="sse"]');
              extension.src = extension.src.replace('4.0.2', '4.0.0-beta5');
            }"""
        )
        compatibility = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
        assert compatibility["compatibilityState"] == "mismatch"
        assert compatibility["mismatches"] == ["sse.pin"]
        for source, mismatches in [
            (_GA_CDN + "dist/ext/fake-sse.min.js", ["sse.path"]),
            (f"https://unpkg.com/htmx.org@{_GA_VERSION}/dist/ext/htmx-2-compat.js", ["sse.path"]),
            ("https://unpkg.com/htmx.org/dist/ext/hx-sse.js", ["sse.pin"]),
            (f"https://unpkg.com/htmx.org@{_GA_VERSION}/dist/ext/hx-sse.js?query=1#hash", []),
            ("/assets/application-stream.js", []),
        ]:
            page.locator('[data-chirp-htmx-extension="sse"]').evaluate(
                "(extension, source) => { extension.src = source; }", source
            )
            compatibility = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
            assert compatibility["mismatches"] == mismatches, compatibility
            assert compatibility["compatibilityState"] == ("mismatch" if mismatches else "matched")
        page.evaluate(
            """source => {
              document.querySelector('[data-chirp-htmx-extension="sse"]').src = source;
              document.querySelector('meta[data-chirp="htmx-config"]')
                .setAttribute('data-chirp-htmx-version', '4.0.0-beta5');
              window.htmx.config.defaultTimeout = 42;
            }""",
            _GA_CDN + "dist/ext/hx-sse.min.js",
        )
        compatibility = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
        assert compatibility["compatibilityState"] == "mismatch"
        assert compatibility["mismatches"] == ["policy.pin", "policy.defaultTimeout"]
        assert unexpected_urls == []
        assert page_errors == []
    finally:
        page.close()


@pytest.mark.issue(545)
def test_managed_preview_bundle_csp_sse_and_devtools(
    preview_base_url: str,
    browser,
) -> None:
    page = browser.new_page()
    page.set_default_timeout(5_000)
    errors: list[str] = []
    requests: list[str] = []
    swap_headers: dict[str, str] = {}
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda message: errors.append(message.text) if message.type == "error" else None,
    )

    def record_request(request) -> None:
        requests.append(request.url)
        if request.url.endswith("/swap"):
            swap_headers.update(request.headers)

    page.on("request", record_request)
    page.add_init_script(
        """window.__previewEvents = {legacy: 0, native: 0};
        function recordsResult(event) {
          const detail = event.detail || {};
          const target = detail.target || (detail.ctx && detail.ctx.target);
          return target && target.id === "result";
        }
        document.addEventListener("htmx:afterSwap", (event) => {
          if (recordsResult(event)) window.__previewEvents.legacy++;
        });
        document.addEventListener("htmx:after:swap", (event) => {
          if (recordsResult(event)) window.__previewEvents.native++;
        });"""
    )
    try:
        response = page.goto(preview_base_url, wait_until="load", timeout=_TIMEOUT_MS)
        assert response is not None
        assert response.status == 200
        page.wait_for_function(
            "() => !!window.htmx && !!window.ChirpHtmxDebug",
            timeout=_TIMEOUT_MS,
        )

        compatibility = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
        scripts = page.locator("script").evaluate_all(
            "items => items.map(item => ({src: item.src, chirp: item.dataset.chirp, "
            "tier: item.dataset.chirpHtmxTier, version: item.dataset.chirpHtmxVersion}))"
        )
        assert compatibility["configuredTier"] == "4-preview", {
            "compatibility": compatibility,
            "scripts": scripts,
        }
        assert compatibility["configuredVersion"] == "4.0.0-beta5"
        assert compatibility["liveVersion"] == "4.0.0-beta5"
        assert compatibility["extensionRoles"] == ["compat", "sse"]
        assert compatibility["duplicates"] == []
        assert compatibility["compatibilityState"] == "matched"
        assert [asset["role"] for asset in compatibility["sources"]] == [
            "core",
            "compat",
            "sse",
        ]

        csp = response.headers.get("content-security-policy", "")
        nonce = csp.split("'nonce-", 1)[1].split("'", 1)[0]
        script_nonces = page.locator('script[data-chirp-htmx-tier="4-preview"]').evaluate_all(
            "scripts => scripts.map(script => script.nonce)"
        )
        assert script_nonces == [nonce, nonce, nonce]

        page.locator("#preview-swap").click()
        page.wait_for_function(
            "() => document.querySelector('#result')?.textContent === 'Swapped'",
            timeout=_TIMEOUT_MS,
        )
        assert "text/event-stream" in swap_headers.get("accept", "")
        events = page.evaluate("() => window.__previewEvents")
        assert events["legacy"] == 1
        assert events["native"] == 1

        assert len([url for url in requests if "htmx.org@4.0.0-beta5" in url]) == 3

        page.evaluate(
            """() => document.querySelector('[data-chirp="htmx"]')
              .setAttribute('data-chirp-htmx-version', '4.0.0-beta6')"""
        )
        mismatch = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
        assert mismatch["compatibilityState"] == "mismatch"
        # htmx 4's fetch-backed SSE reader can surface this Chromium message
        # when hx-sse:close aborts the body after the expected `done` event.
        unexpected_errors = [error for error in errors if error != "BodyStreamBuffer was aborted"]
        assert not unexpected_errors, errors
    finally:
        page.close()


@pytest.mark.issue(548)
def test_managed_preview_default_contracts(
    managed_runtime: tuple[str, str],
    ga_assets: dict[str, bytes],
    browser,
) -> None:
    base_url, version = managed_runtime
    page = browser.new_page()
    unexpected_urls = (
        _route_ga_assets(page, base_url, ga_assets)[1] if version == _GA_VERSION else []
    )
    page.set_default_timeout(_TIMEOUT_MS)
    queue_order: list[str] = []
    delete_payloads: list[str | None] = []

    def record_request(request) -> None:
        if request.url.endswith("/queue"):
            queue_order.append("request")
        if "/delete" in request.url:
            delete_payloads.append(request.post_data)

    def record_response(response) -> None:
        if response.url.endswith("/queue"):
            queue_order.append("response")

    page.on("request", record_request)
    page.on("response", record_response)
    try:
        page.goto(base_url, wait_until="load")
        page.wait_for_function("() => !!window.htmx")
        assert page.evaluate("() => window.htmx.version") == version

        policy = page.evaluate(
            """() => ({
              noSwap: window.htmx.config.noSwap,
              timeout: window.htmx.config.defaultTimeout,
              inheritance: window.htmx.config.implicitInheritance,
            })"""
        )
        assert policy == {
            "noSwap": [204, 304, "5xx"],
            "timeout": 60_000,
            "inheritance": True,
        }
        compatibility = page.evaluate("() => window.ChirpHtmxDebug.getHtmxCompatibility()")
        assert compatibility["clientPolicy"]["declared"] == {
            "noSwap": [204, 304, "5xx"],
            "defaultTimeout": 60_000,
            "compat": {"swapErrorResponseCodes": True},
        }
        assert compatibility["clientPolicy"]["live"]["queue"] == "hx-sync"

        page.locator("#inherit-load").click()
        page.wait_for_function(
            "() => document.querySelector('#inherited')?.textContent.includes('Inherited')"
        )

        page.locator("#validation-load").click()
        page.wait_for_function(
            "() => document.querySelector('#validation')?.textContent === 'Validation failed'"
        )

        page.locator("#failure-load").click()
        page.wait_for_timeout(100)
        assert page.locator("#shell").count() == 1
        assert page.locator("#shell").inner_text().startswith("Managed htmx 4")

        page.locator("#oob-load").click()
        page.wait_for_function(
            """() => document.querySelector('#main-result')?.textContent.includes('Main updated') &&
              document.querySelector('#oob-result')?.textContent.includes('OOB updated')"""
        )
        assert page.evaluate("() => window.__swapOrder.slice(0, 2)") == ["main", "oob"]

        page.locator("#delete-no-fields").click()
        page.wait_for_function(
            "() => document.querySelector('#delete-result')?.textContent.includes('missing')"
        )
        page.reload(wait_until="load")
        page.wait_for_function("() => !!window.htmx")
        page.locator("#delete-with-fields").click()
        page.wait_for_function(
            "() => document.querySelector('#delete-result')?.textContent.trim() === '42'"
        )
        assert page.locator("#delete-result").inner_text().strip() == "42", delete_payloads

        page.locator("#slow-load").click()
        page.wait_for_timeout(300)
        assert page.locator("#slow-result").inner_text() == "Ready"
        timeout_errors = page.evaluate("() => window.ChirpHtmxDebug.getState().errors.slice()")
        assert "Timeout" in [error["title"] for error in timeout_errors], timeout_errors

        page.evaluate(
            """() => {
              document.querySelector('#queue-load').click();
              document.querySelector('#queue-load').click();
            }"""
        )
        page.wait_for_function(
            "() => document.querySelector('#queue-result')?.textContent.includes('Queued')"
        )
        queue_deadline = time.monotonic() + (_TIMEOUT_MS / 1_000)
        while len(queue_order) < 4 and time.monotonic() < queue_deadline:
            page.wait_for_timeout(50)
        assert queue_order == ["request", "response", "request", "response"]
        queue_records = page.evaluate(
            """() => window.ChirpHtmxDebug.getState().records
              .filter(record => record.path.includes('/queue'))"""
        )
        assert len(queue_records) == 2
        assert all(
            record["synchronization"] == {"owner": "this", "strategy": "queue all"}
            for record in queue_records
        )

        page.locator("#history-next").click()
        page.wait_for_function("() => window.location.pathname === '/history/next'")
        page.go_back(wait_until="load")
        assert page.url.rstrip("/") == base_url.rstrip("/")
        assert page.locator("#shell").count() == 1
        history_kinds = page.evaluate(
            "() => window.ChirpHtmxDebug.getState().historyEvents.map(event => event.kind)"
        )
        assert "push" in history_kinds
        assert "restore" in history_kinds
        assert unexpected_urls == []
    finally:
        page.close()


@pytest.mark.issue(549)
def test_preview_timing_migration_uses_rendered_data_and_target_lifecycle(
    managed_runtime: tuple[str, str],
    ga_assets: dict[str, bytes],
    browser,
) -> None:
    base_url, version = managed_runtime
    page = browser.new_page()
    unexpected_urls = (
        _route_ga_assets(page, base_url, ga_assets)[1] if version == _GA_VERSION else []
    )
    try:
        page.goto(base_url, wait_until="load", timeout=_TIMEOUT_MS)
        page.wait_for_function("() => !!window.htmx && Array.isArray(window.__timingEvents)")
        assert page.evaluate("() => window.htmx.version") == version
        page.locator("#timing-load").click()
        page.wait_for_function("() => window.__timingEvents.length === 2")
        assert page.evaluate("() => window.__timingEvents") == [
            {
                "phase": "before-settle",
                "event": "dom-updated",
                "target": "timing-result",
            },
            {
                "phase": "after-settle",
                "event": "ui-settled",
                "target": "timing-result",
            },
        ]
        assert unexpected_urls == []
    finally:
        page.close()


@pytest.mark.slow
@pytest.mark.issue(553)
def test_preview_native_sse_reconnect_partials_oob_named_events_and_cleanup(
    preview_base_url: str,
    browser,
) -> None:
    page = browser.new_page()
    try:
        page.goto(preview_base_url, wait_until="load", timeout=_TIMEOUT_MS)
        page.locator("#sse-feed-two").wait_for(timeout=_TIMEOUT_MS)
        page.wait_for_function(
            """() => document.body.dataset.sseNotice === 'named payload' &&
              document.querySelector('#sse-hold')?.textContent.trim() === 'connected' &&
              document.querySelector('#sse-hold-source').dataset.sseState === 'connected' &&
              document.querySelector('#sse-source').dataset.sseState === 'disconnected'""",
            timeout=_TIMEOUT_MS,
        )

        assert page.locator("#sse-main").inner_text() == "main one"
        assert page.locator("#sse-status").inner_text() == "OOB one"
        assert page.locator("#sse-feed li").all_inner_texts() == ["feed one", "feed two"]
        assert page.locator("#sse-source").count() == 1

        page.evaluate(
            """() => {
              window.__sseGeneratorErrorObserved = false;
              const source = new EventSource('/events/error');
              source.addEventListener('error', () => {
                window.__sseGeneratorErrorObserved = true;
                source.close();
              });
            }"""
        )
        page.wait_for_function(
            """async () => {
              const response = await fetch('/__chirp/debug/traces.json', {cache: 'no-store'});
              const payload = await response.json();
              const records = payload.records.filter(record => record.path === '/events');
              const errorRecords = payload.records.filter(
                record => record.path === '/events/error');
              return window.__sseGeneratorErrorObserved &&
                records.some(record => record.phase === 'start' &&
                record.data.dialect === 'htmx4') &&
                records.some(record => record.phase === 'event' &&
                  record.data.message_class === 'targeted-partial' &&
                  record.data.target === '#sse-feed') &&
                records.some(record => record.phase === 'event' &&
                  record.data.message_class === 'oob-html' && record.data.id === '2') &&
                records.some(record => record.phase === 'event' &&
                  record.data.message_class === 'named-dom-event') &&
                errorRecords.some(record => record.phase === 'generator_error');
            }""",
            timeout=_TIMEOUT_MS,
        )
        traces = page.evaluate(
            """async () => {
              const response = await fetch('/__chirp/debug/traces.json', {cache: 'no-store'});
              return (await response.json()).records.filter(record => record.path === '/events');
            }"""
        )
        assert all("named payload" not in str(record["data"]) for record in traces)

        page.locator("#sse-hold-source").evaluate("element => element.remove()")
        page.wait_for_function(
            """async () => {
              const response = await fetch('/events/hold-state', {cache: 'no-store'});
              return (await response.text()) === 'closed';
            }""",
            timeout=_TIMEOUT_MS,
        )
    finally:
        page.close()


@pytest.mark.slow
@pytest.mark.issue(544)
def test_preview_signals_repeat_replace_and_reconnect_without_duplicate_updates(
    signal_preview_base_url: str,
    browser,
) -> None:
    page = browser.new_page()
    try:
        page.goto(signal_preview_base_url, wait_until="load", timeout=_TIMEOUT_MS)
        sinks = page.locator('[data-chirp-signal="preview_balance"]')
        assert sinks.count() == 2
        assert page.locator('[hx-sse\\:connect^="/_chirp/live"]').count() == 1
        page.wait_for_function(
            """async () => {
              const response = await fetch('/__chirp/debug/traces.json', {cache: 'no-store'});
              return (await response.json()).records.some(record =>
                record.path.startsWith('/_chirp/live') && record.phase === 'start');
            }""",
            timeout=_TIMEOUT_MS,
        )
        page.locator('[data-sse-state="connected"]').wait_for(state="attached", timeout=_TIMEOUT_MS)

        page.evaluate("() => fetch('/signals/set?value=9', {method: 'POST'})")
        page.wait_for_function(
            """() => [...document.querySelectorAll('[data-chirp-signal="preview_balance"]')]
              .every(element => element.textContent === '9')""",
            timeout=_TIMEOUT_MS,
        )

        sinks.first.evaluate("element => element.remove()")
        page.evaluate("() => fetch('/signals/set', {method: 'POST'})")
        page.wait_for_function(
            """() => document.querySelector('[data-chirp-signal="preview_balance"]')
              ?.textContent === ''""",
            timeout=_TIMEOUT_MS,
        )

        page.locator("#signal-region").evaluate(
            """element => {
              element.innerHTML = '<em id="replacement-signal" '
                + 'data-chirp-signal="preview_balance">seed</em>';
            }"""
        )
        page.evaluate("() => fetch('/signals/set?value=12', {method: 'POST'})")
        page.wait_for_function(
            "() => document.querySelector('#replacement-signal')?.textContent === '12'",
            timeout=_TIMEOUT_MS,
        )

        page.evaluate(
            """() => {
              const oldConnection = document.querySelector('[hx-sse\\\\:connect^="/_chirp/live"]');
              oldConnection.outerHTML = '<div id="replacement-signal-connection" '
                + 'hx-sse:connect="/_chirp/live?topics=preview_balance">'
                + '<span id="reconnected-signal" data-chirp-signal="preview_balance">seed</span>'
                + '</div>';
              const connection = document.querySelector('#replacement-signal-connection');
              window.htmx.process(connection);
              window.__signalMutations = 0;
              new MutationObserver(() => { window.__signalMutations += 1; }).observe(
                document.querySelector('#reconnected-signal'), {childList: true, subtree: true}
              );
            }"""
        )
        page.locator('#replacement-signal-connection[data-sse-state="connected"]').wait_for(
            state="attached", timeout=_TIMEOUT_MS
        )
        page.evaluate("() => fetch('/signals/set?value=13', {method: 'POST'})")
        page.wait_for_function(
            """() => document.querySelector('#reconnected-signal')?.textContent === '13' &&
              window.__signalMutations >= 1""",
            timeout=_TIMEOUT_MS,
        )
        page.wait_for_timeout(200)
        assert page.evaluate("() => window.__signalMutations") == 1

        page.wait_for_function(
            """async () => {
              const response = await fetch('/__chirp/debug/traces.json', {cache: 'no-store'});
              const records = (await response.json()).records;
              return records.some(record => record.path.startsWith('/_chirp/live') &&
                record.phase === 'event' && record.data.message_class === 'signal-partial' &&
                record.data.target === '[data-chirp-signal="preview_balance"]');
            }""",
            timeout=_TIMEOUT_MS,
        )
    finally:
        page.close()


@pytest.mark.issue(553)
def test_generated_sse_scaffold_uses_one_active_connection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ga_assets: dict[str, bytes],
    browser,
) -> None:
    import asyncio
    import runpy
    from threading import Event

    from playwright.sync_api import expect
    from pounce.testing import TestServer

    from chirp.cli import main

    monkeypatch.chdir(tmp_path)
    main(["new", "sseapp", "--sse"])
    project = tmp_path / "sseapp"
    app_path = project / "app.py"
    source = app_path.read_text()
    worker_mode = 'worker_mode="async"'
    assert worker_mode in source
    app_path.write_text(
        source.replace(worker_mode, f'{worker_mode}, htmx=True, htmx_version="{_GA_VERSION}"')
    )
    monkeypatch.setenv("CHIRP_SECRET_KEY", "sse-scaffold-browser-proof")
    monkeypatch.chdir(project)
    monkeypatch.syspath_prepend(str(project))
    monkeypatch.delitem(sys.modules, "project_paths", raising=False)
    try:
        app = runpy.run_path(str(app_path))["app"]
    finally:
        sys.modules.pop("project_paths", None)

    release_stream = Event()

    async def hold_stream_open(scope, receive, send):
        async def keep_first_response_open(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                # Deliver the generated event but hold EOF to exclude normal reconnects.
                while not release_stream.is_set():
                    await asyncio.sleep(0.01)
            await send(message)

        if scope["type"] == "http" and scope["path"] == "/stream":
            await app(scope, receive, keep_first_response_open)
        else:
            await app(scope, receive, send)

    with TestServer(hold_stream_open, compression=False) as server:
        page = browser.new_page()
        requests: list[str] = []
        errors: list[str] = []

        def record_stream(request) -> None:
            if request.url == server.url + "/stream":
                requests.append(request.url)

        page.on("request", record_stream)
        page.on("pageerror", lambda error: errors.append(str(error)))
        loaded_assets, unexpected_urls = _route_ga_assets(page, server.url, ga_assets)
        try:
            response = page.goto(server.url, timeout=_TIMEOUT_MS)
            assert response is not None
            assert response.status == 200
            output = page.locator(".sse-output")
            expect(output).to_have_text("Hello from SSE!")
            expect(output).to_be_visible()
            # Swapped nodes may start an inherited load trigger on the next event loop turn.
            page.wait_for_timeout(250)
            assert requests == [server.url + "/stream"]
            assert sorted(loaded_assets) == sorted(ga_assets)
            assert not unexpected_urls
            assert not errors
        finally:
            release_stream.set()
            page.close()
