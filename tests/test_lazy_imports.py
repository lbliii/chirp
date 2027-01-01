"""Tests for chirp.__init__ — lazy import registry covers all public names."""

import subprocess
import sys

import pytest

import chirp

EXPECTED_PUBLIC_API = [
    "CHIRP_CAPABILITIES",
    "CHIRP_DEFER_PENDING_KEY",
    "DEFERRED",
    "LLM",
    "OOB",
    "STOP_POLLING",
    "AIError",
    "Action",
    "AnnouncementHandoff",
    "AnyResponse",
    "App",
    "AppConfig",
    "AuthConfig",
    "AuthMiddleware",
    "BlockRef",
    "ChangeEvent",
    "CheckResult",
    "ChirpError",
    "ChirpPlugin",
    "ConfigurationError",
    "ContractCheck",
    "ContractCheckSnapshot",
    "ContractIssue",
    "DeferredCache",
    "DependencyIndex",
    "EventStream",
    "FileResponse",
    "FocusHandoff",
    "FormAction",
    "FormBindingError",
    "Fragment",
    "HTTPError",
    "HealthCheck",
    "HtmxDetails",
    "HypermediaHandoff",
    "InlineTemplate",
    "JSONResponse",
    "MarkdownRenderer",
    "MethodNotAllowed",
    "Middleware",
    "MutationResult",
    "Next",
    "NotFound",
    "Page",
    "PageComposition",
    "PayloadTooLarge",
    "ProviderError",
    "ProviderNotInstalledError",
    "ReactiveBus",
    "Redirect",
    "RegionUpdate",
    "RenderPlan",
    "Request",
    "RequestUrlScope",
    "Response",
    "SSEEvent",
    "SessionConfig",
    "SessionMiddleware",
    "SessionSignalConfig",
    "SessionSignalMiddleware",
    "Severity",
    "ShellAction",
    "ShellActionZone",
    "ShellActions",
    "ShellActionsRenderer",
    "ShellMenuItem",
    "ShellSubmitSurface",
    "SignalEmit",
    "Stream",
    "StructuredOutputError",
    "Suspense",
    "SwapResolution",
    "Template",
    "TemplateStream",
    "TitleHandoff",
    "ToolCallEvent",
    "ToolDef",
    "ToolEventBus",
    "ToolRegistry",
    "ValidationError",
    "ViewRef",
    "WebMCPForm",
    "apply_handoff",
    "cache_view",
    "current_user",
    "form_from",
    "form_or_errors",
    "form_values",
    "g",
    "get_cache",
    "get_render_plan",
    "get_request",
    "get_session",
    "get_user",
    "hx_redirect",
    "is_safe_url",
    "login",
    "login_required",
    "logout",
    "reactive_stream",
    "regenerate_session",
    "requires",
    "resolve_navigation_swap",
    "secure_stack",
]


@pytest.mark.parametrize("name", chirp.__all__)
def test_all_names_resolve(name: str) -> None:
    """Every name in __all__ must resolve via __getattr__ without error."""
    obj = getattr(chirp, name)
    assert obj is not None, f"chirp.{name} resolved to None"


def test_all_names_in_lazy_registry() -> None:
    """Every name in __all__ has a corresponding entry in _LAZY_IMPORTS."""
    missing = set(chirp.__all__) - set(chirp._LAZY_IMPORTS)
    assert not missing, (
        f"Names in __all__ but not in _LAZY_IMPORTS: {sorted(missing)}. "
        f"Add them to _LAZY_IMPORTS in chirp/__init__.py."
    )


def test_lazy_registry_no_extras() -> None:
    """Every name in _LAZY_IMPORTS should be in __all__ (public API contract)."""
    extras = set(chirp._LAZY_IMPORTS) - set(chirp.__all__)
    assert not extras, (
        f"Names in _LAZY_IMPORTS but not in __all__: {sorted(extras)}. "
        f"Either add them to __all__ or remove from _LAZY_IMPORTS."
    )


def test_unknown_name_raises_attribute_error() -> None:
    """Accessing an unregistered name raises AttributeError."""
    with pytest.raises(AttributeError, match="no attribute"):
        chirp.__getattr__("ThisDoesNotExist")


def test_public_api_snapshot() -> None:
    """Top-level imports should change deliberately, not by accident."""
    assert chirp.__all__ == EXPECTED_PUBLIC_API


@pytest.mark.issue(421)
def test_public_api_status_covers_all_exports() -> None:
    """Every public export has an explicit stability classification."""
    assert set(chirp._API_STATUS) == set(chirp.__all__)
    assert set(chirp._API_STATUS.values()) == {"debug", "provisional", "stable"}


def _modules_after(import_stmt: str) -> set[str]:
    code = f"import sys; {import_stmt}; print('\\n'.join(sorted(sys.modules)))"
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    return set(out.stdout.split())


@pytest.mark.parametrize(
    ("statement", "unrelated_package"),
    [
        ("from chirp.data import Database", "chirp.contracts"),
        ("from chirp.contracts import check_hypermedia_surface", "chirp.data"),
    ],
)
def test_data_and_contracts_import_independently(statement: str, unrelated_package: str) -> None:
    assert unrelated_package not in _modules_after(statement)


def test_contract_types_do_not_load_checks_or_rendering() -> None:
    modules = _modules_after("from chirp import Severity")
    assert modules.isdisjoint(
        {
            "chirp.app",
            "chirp.contracts.checker",
            "chirp.contracts.surface_diff",
            "chirp.server",
            "chirp.webmcp",
            "kida",
        }
    )
    assert not any(name.startswith("chirp.contracts.rules_") for name in modules)


def test_finding_git_root_does_not_load_the_contract_checker() -> None:
    modules = _modules_after(
        "from chirp.contracts import find_git_root; assert find_git_root().is_dir()"
    )
    assert "chirp.contracts.checker" not in modules


def test_contract_exports_are_discoverable_and_keep_their_identity() -> None:
    code = """
from importlib import import_module
import sys
import chirp.contracts as contracts

assert set(contracts.__all__) <= set(dir(contracts))
assert "chirp.contracts.checker" not in sys.modules
from chirp.contracts import *
for name in contracts.__all__:
    obj = globals()[name]
    assert obj is getattr(contracts, name), name
    assert obj.__module__ != "chirp.contracts", name
    assert obj is getattr(import_module(obj.__module__), name), name
"""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_html_inject_does_not_import_the_asgi_response_sender() -> None:
    assert "chirp.server.sender" not in _modules_after("from chirp.middleware import HTMLInject")


@pytest.mark.parametrize("available", [False, True])
def test_devtools_loads_optional_highlighter_only_on_use(available: bool) -> None:
    code = """
import sys
from types import ModuleType
from chirp import App
from chirp.server.htmx_debug import highlight_code
assert "rosettes" not in sys.modules
if sys.argv[1] == "True":
    module = ModuleType("rosettes")
    module.supports_language = lambda language: language == "python"
    module.highlight = lambda code, language: f"<code>{language} {code}</code>"
    sys.modules["rosettes"] = module
    assert highlight_code("x", "python") == "<code>python x</code>"
else:
    sys.modules["rosettes"] = None
assert highlight_code("<tag>&", "unknown") == (
    '<pre class="chirp-hl-fallback"><code>&lt;tag&gt;&amp;</code></pre>'
)
"""
    subprocess.run([sys.executable, "-c", code, str(available)], check=True)


def test_app_import_defers_devtools_assets_until_the_debug_script_is_served() -> None:
    # Observe a fresh interpreter: importing this suite resolves the public registry.
    code = """
import asyncio
from pathlib import Path
import sys
from threading import get_ident

asset_reads = []

def observe(event, args):
    if event == "open" and isinstance(args[0], str):
        path = Path(args[0])
        if path.suffix == ".js" and path.parent.parts[-2:] == ("devtools", "js"):
            asset_reads.append((path.name, get_ident()))

sys.addaudithook(observe)
from chirp import App, AppConfig
assert not asset_reads, f"App imported DevTools assets: {asset_reads}"

from chirp.testing import TestClient

async def main():
    app = App(AppConfig(debug=True))
    async with TestClient(app) as client:
        assert not asset_reads, f"DevTools assets opened before the first request: {asset_reads}"
        first = await client.get("/__chirp/debug/htmx.js")
        reads = asset_reads.copy()
        second = await client.get("/__chirp/debug/htmx.js")
    assert first.status == second.status == 200
    assert first.content_type.startswith("application/javascript")
    assert "__chirpHtmxDebugBooted" in first.text
    assert first.text == second.text
    assert {name for name, _ in reads} == {
        "state.js", "helpers.js", "highlight.js", "collectors.js", "ui.js", "inspector.js", "errors.js"
    }, reads
    assert reads == asset_reads, asset_reads
    assert all(thread != get_ident() for _, thread in reads), reads
    from chirp.server.htmx_debug import HTMX_DEBUG_BOOT_JS
    assert HTMX_DEBUG_BOOT_JS == first.text

asyncio.run(main())
"""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_import_chirp_does_not_load_importlib_metadata() -> None:
    """``import chirp`` must not pay for package metadata until ``__version__``."""
    mods = _modules_after("import chirp")
    assert "importlib.metadata" not in mods


def test_chirp_version_resolves_lazily_and_stays_public() -> None:
    code = """
import sys
import chirp

assert "importlib.metadata" not in sys.modules
assert "__version__" in dir(chirp)
version = chirp.__version__
assert isinstance(version, str) and version
assert chirp.__version__ is version
from chirp import __version__ as imported
assert imported == version
"""
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.issue(973)
def test_import_chirp_does_not_import_skill() -> None:
    """``import chirp`` must not eagerly load the provisional skill submodule."""
    mods = _modules_after("import chirp")
    assert "chirp.skill" not in mods
    assert not any(name.startswith("chirp.skill.") for name in mods)


@pytest.mark.issue(973)
def test_import_skill_does_not_import_cryptography() -> None:
    """``import chirp.skill`` stays light — cryptography loads on call paths."""
    mods = _modules_after("import chirp.skill")
    assert "cryptography" not in mods
    assert not any(name.startswith("cryptography.") for name in mods)


def test_reading_skill_description_keeps_checker_and_crypto_lazy() -> None:
    mods = _modules_after(
        "from chirp.skill import Skill, SkillContractRecord\n"
        "assert isinstance(Skill('demo', version='1', key_id='key').description, SkillContractRecord)"
    )
    assert "chirp.contracts.rules_skill_contract" not in mods
    assert "chirp.contracts.checker" not in mods
    assert "cryptography" not in mods


@pytest.mark.issue(973)
def test_skill_names_are_not_top_level_exports() -> None:
    """Envelope / use_skill stay submodule-only (milo provisional posture)."""
    for name in (
        "Envelope",
        "sign_envelope",
        "verify_envelope",
        "Skill",
        "SkillContractRecord",
        "use_skill",
        "Manifest",
        "assemble_manifest",
        "compute_content_digest",
    ):
        assert name not in chirp.__all__
        with pytest.raises(AttributeError):
            getattr(chirp, name)


def test_production_profile_is_opt_in_and_defers_sessions():
    modules = _modules_after("from chirp import App; App().freeze()")
    assert "chirp.production" not in modules
    assert "chirp.app.production" not in modules
    assert "itsdangerous" not in _modules_after("import chirp.production")


def test_stateless_profile_serves_without_the_sessions_extra():
    code = """
import sys
sys.modules["itsdangerous"] = None
import asyncio
from chirp import AppConfig
from chirp.production import ProductionProfile, Tenant
from chirp.testing import TestClient

app = ProductionProfile(
    config=AppConfig(env="production", secret_key="test-secret", allowed_hosts=("docs.example",)),
    auth=None, resolve_tenant=lambda request: request.path_params["site"],
    stateless_routes={("GET", "/docs/{site}")},
).build()

@app.route("/docs/{site}")
def index(tenant: Tenant):
    return tenant.id

async def serve():
    async with TestClient(app) as client:
        response = await client.get("/docs/open", headers={"host": "docs.example"})
        assert response.text == "open"
        assert response.header("set-cookie") is None

asyncio.run(serve())
assert "chirp.middleware.sessions" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_app_without_cookie_sessions_starts_without_itsdangerous() -> None:
    """The optional signer is required only when constructing a cookie store."""
    code = """
import sys
sys.modules["itsdangerous"] = None
from chirp import App

app = App()
app.freeze()
from chirp import SessionConfig, SessionMiddleware
from chirp.errors import ConfigurationError

try:
    SessionMiddleware(SessionConfig(secret_key="test"))
except ConfigurationError as exc:
    assert "itsdangerous" in str(exc)
else:
    raise AssertionError("A signed-cookie store requires itsdangerous")
"""
    subprocess.run([sys.executable, "-c", code], check=True)
