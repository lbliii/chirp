"""Contract surfacing for the MCP legacy-client offramp (#967)."""

import subprocess
import sys
from pathlib import Path

import pytest
from kida import Environment

from chirp import App, AppConfig
from chirp.contracts.rules_mcp_legacy import check_mcp_legacy_offramp
from chirp.contracts.types import Severity
from chirp.tools.events import ToolEventBus
from chirp.tools.registry import compile_tools


def test_checking_apps_with_and_without_tools_does_not_import_the_mcp_handler() -> None:
    code = """
import sys

from chirp.contracts import check_hypermedia_surface
assert "chirp.tools.handler" not in sys.modules, "importing contracts loaded the MCP handler"

from chirp import App, AppConfig

def ping() -> str:
    return "pong"

for has_tools in (False, True):
    app = App(AppConfig(skip_contract_checks=True, mcp_path="/remote-tools"))
    if has_tools:
        app.tool("ping", description="Ping")(ping)
    app.freeze()
    result = check_hypermedia_surface(app)
    routes = [issue.route for issue in result.issues if issue.category == "mcp_legacy"]
    assert routes == (["/remote-tools"] if has_tools else []), routes
    assert "chirp.tools.handler" not in sys.modules, f"checking app with {has_tools=} loaded handler"
"""
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.issue(967)
def test_mcp_legacy_offramp_info_when_tools_registered() -> None:
    registry = compile_tools(
        [("greet", "Greet", lambda name: f"hi {name}")],
        ToolEventBus(),
    )
    issues = check_mcp_legacy_offramp(registry, mcp_path="/mcp")
    assert len(issues) == 1
    assert issues[0].category == "mcp_legacy"
    assert issues[0].severity == Severity.INFO
    assert "2024-11-05" in issues[0].message
    assert "2027-07-28" in issues[0].message
    assert issues[0].route == "/mcp"


@pytest.mark.issue(967)
def test_mcp_legacy_offramp_silent_without_tools() -> None:
    assert check_mcp_legacy_offramp(None) == []
    empty = compile_tools([], ToolEventBus())
    assert check_mcp_legacy_offramp(empty) == []


@pytest.mark.issue(967)
def test_app_check_surfaces_mcp_legacy(tmp_path: Path) -> None:
    from chirp.contracts.checker import check_hypermedia_surface

    app = App(AppConfig(template_dir=tmp_path, skip_contract_checks=True))

    @app.tool("ping", description="Ping")
    def ping() -> str:
        return "pong"

    app.freeze()
    result = check_hypermedia_surface(app)
    issues = [i for i in result.issues if i.category == "mcp_legacy"]
    assert len(issues) == 1
    assert issues[0].severity == Severity.INFO


@pytest.mark.issue(967)
@pytest.mark.parametrize("has_tools", [True, False])
def test_app_check_mcp_legacy_without_template_loader(
    has_tools: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    app = App(AppConfig(mcp_path="/remote-tools"), kida_env=Environment())
    if has_tools:

        @app.tool("ping", description="Ping")
        def ping() -> str:
            return "pong"

    app.check()
    output = capsys.readouterr().out
    assert ("MCP endpoint '/remote-tools' bridges legacy protocol" in output) == has_tools
