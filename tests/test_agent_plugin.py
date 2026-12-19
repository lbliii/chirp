"""Exercise the documented Stop protocol using Chirp's installed checker."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/chirp-verify"
SCRIPT = PLUGIN / "hooks/verify.py"
TRUST = "CHIRP_VERIFY_TRUST_ROOT"
APP = """\
from pathlib import Path
from chirp import App
from chirp.config import AppConfig
from chirp.contracts import FragmentContract, SSEContract, contract

Path("imported").touch()
app = App(AppConfig(template_dir="templates"))

@app.route("/events")
@contract(returns=SSEContract(fragments=(FragmentContract("chat.html", "status"),)))
async def events():
    raise AssertionError("Static contract verification must not call the handler")
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project with spaces"
    root.mkdir()
    (root / ".git").mkdir()
    (root / "templates").mkdir()
    (root / "templates/chat.html").write_text("{% block status %}<p>Ready</p>{% endblock %}")
    (root / "app.py").write_text(APP)
    (root / ".chirp-verify.json").write_text('{"app":"app:app"}')
    return root


def _env(trusted_root=None):
    env = dict(os.environ)
    env.pop(TRUST, None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.defpath
    if trusted_root is not None:
        env[TRUST] = str(trusted_root)
    return env


def _stop(cwd, *, trusted_root=None, retry=False):
    env = _env(trusted_root)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN)
    config = json.loads((PLUGIN / "hooks/hooks.json").read_text())
    command = config["hooks"]["Stop"][0]["hooks"][0]["command"]
    # Exercise the checked-in shell command exactly as the two clients do.
    return subprocess.run(  # noqa: S602
        command,
        shell=True,
        cwd=cwd,
        input=json.dumps({"hook_event_name": "Stop", "cwd": str(cwd), "stop_hook_active": retry}),
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


def _manual(root, *options):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--root", str(root), *options],
        env=_env(),
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


def test_plugin_manifests_and_discovery():
    portable = json.loads((PLUGIN / "plugin.json").read_text())
    claude = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
    codex_market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())
    claude_market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    assert portable["name"] == claude["name"] == "chirp-verify"
    assert portable["version"] == claude["version"]
    assert (PLUGIN / portable["extensions"]["com.openai"]["hooks"]).is_file()
    assert ROOT / codex_market["plugins"][0]["source"]["path"] == PLUGIN
    assert ROOT / claude_market["plugins"][0]["source"] == PLUGIN
    assert (PLUGIN / "skills/verify-chirp/SKILL.md").is_file()


def test_untrusted_worktree_does_not_import_app(project):
    for root in (None, project.parent):
        outcome = _stop(project, trusted_root=root)
        assert (outcome.returncode, outcome.stdout, outcome.stderr) == (0, "", "")
        assert not (project / "imported").exists()
    assert _manual(project).returncode == 2
    assert not (project / "imported").exists()


def test_nested_worktree_does_not_inherit_trust(project):
    nested = project / "nested"
    nested.mkdir()
    (nested / ".git").write_text("gitdir: elsewhere\n")
    assert _stop(nested, trusted_root=project).returncode == 0
    assert not (project / "imported").exists()


def test_trusted_project_without_marker_is_silent(project):
    (project / ".chirp-verify.json").unlink()
    assert _stop(project, trusted_root=project).returncode == 0
    assert not (project / "imported").exists()


def test_contract_check_and_retry(project):
    assert _stop(project / "templates", trusted_root=project).returncode == 0
    assert (project / "imported").is_file()
    result = _manual(project, "--trust-project")
    assert result.returncode == 0, result.stderr
    assert "No errors" in result.stdout
    assert "coverage" in result.stdout.lower()
    (project / "templates/chat.html").write_text("{% block updated %}<p>Ready</p>{% endblock %}")
    failed = _stop(project, trusted_root=project)
    assert failed.returncode == 2
    assert "status" in failed.stderr
    assert "chat.html" in failed.stderr
    repeated = _stop(project, trusted_root=project, retry=True)
    assert repeated.returncode == 0
    assert "still did not pass after one retry" in json.loads(repeated.stdout)["systemMessage"]
    assert _manual(project, "--trust-project").returncode == 1


def test_configuration_cannot_supply_cli_arguments(project):
    (project / ".chirp-verify.json").write_text('{"app":"app:app --deploy"}')
    result = _stop(project, trusted_root=project)
    assert result.returncode == 2
    assert "must be a Python import" in result.stderr
    assert not (project / "imported").exists()
