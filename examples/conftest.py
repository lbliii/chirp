"""Shared pytest configuration for chirp examples.

Provides the ``example_app`` fixture that loads a fresh App instance
from the ``app.py`` file in the same directory as the test.  Each call
re-executes app.py in an isolated module namespace, so every test starts
with clean state (e.g. the todo list is empty).
"""

import contextlib
import importlib.util
import sys
from pathlib import Path

import pytest

# Ensure project root is on path so tests.helpers is importable
_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from tests.helpers.example_modules import purge_example_modules
from tests.helpers.shape_registry import isolated_shape_registry


@pytest.fixture(autouse=True)
def _isolate_shape_registry():
    """Restore the process-global ``@shape`` registry around each example test.

    Examples that use ``@shape`` register Shapes by name. Behavior tests reload
    ``app.py`` once per test (see ``example_app``), so without restoration the
    second load would collide on duplicate Shape names. This autouse fixture
    snapshots the registry before the test and restores it after, mirroring the
    module-purge isolation already done per load.
    """
    with isolated_shape_registry():
        yield


@pytest.fixture
def example_app(request: pytest.FixtureRequest):
    """Load a fresh App from the sibling app.py next to the test file.

    The example dir goes first on ``sys.path`` for the load, and example-local
    modules are purged before and after so each example resolves its own
    helpers against a clean slate.
    """
    app_dir = Path(request.path).parent
    app_path = app_dir / "app.py"
    module_name = f"example_{app_dir.name}"

    purge_example_modules()
    sys.path.insert(0, str(app_dir))
    spec = importlib.util.spec_from_file_location(module_name, app_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
        yield module.app
    finally:
        with contextlib.suppress(ValueError):
            sys.path.remove(str(app_dir))
        sys.modules.pop(module_name, None)
        purge_example_modules()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch(headless=True)
        except sync_api.Error as exc:
            pytest.skip(f"Chromium not installed for Playwright: {exc}")
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.fixture
def example_browser_url(example_app):
    from pounce.testing import TestServer

    with TestServer(example_app, compression=False) as server:
        yield server.url
