"""Agent context (issue #1111) and ``chirp --version --json`` parity."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from chirp import App, AppConfig
from chirp.cli import main
from chirp.cli._version import version_document, version_facts, version_report

_ROOT = Path(__file__).resolve().parents[2]
_SECRET = "chirp-agent-context-secret-value"
_HUMAN = re.compile(
    r"^chirp (?P<chirp>\S+)(?P<chirp_missing> \[metadata missing\])? "
    r"\(kida (?P<kida>\S+)(?P<kida_missing> \[metadata missing\])?, "
    r"bengal-pounce (?P<pounce>\S+)(?P<pounce_missing> \[metadata missing\])?, "
    r"Python (?P<python>\S+)(?P<python_missing> \[metadata missing\])?"
    r"(?:, dialect (?P<dialect>[^)]+))?\)$"
)
_VERSION_KEYS = (
    "schema",
    "chirp",
    "kida",
    "pounce",
    "python",
    "free_threaded",
    "dialect_id",
    "dialect_digest",
)
_CONTEXT_KEYS = (
    "schema",
    "versions",
    "template_roots",
    "components",
    "component_snippets",
    "truncated",
)
_ROW_KEYS = (
    "name",
    "template",
    "lineno",
    "params",
    "slots",
    "has_default_slot",
    "depends_on",
    "vararg",
    "kwarg",
    "import",
    "call",
    "root",
)


def _invoke(argv: list[str]) -> None:
    try:
        main(argv)
    except SystemExit as exc:
        if exc.code not in {0, None}:
            raise


def _parse_human(line: str) -> dict[str, Any]:
    match = _HUMAN.fullmatch(line.strip())
    assert match is not None, line
    missing = [name for name in ("chirp", "kida", "pounce") if match.group(f"{name}_missing")]
    return {
        "chirp": match.group("chirp"),
        "kida": match.group("kida"),
        "pounce": match.group("pounce"),
        "python": match.group("python"),
        "dialect": match.group("dialect"),
        "missing": missing,
    }


def _assert_public_text(payload: object, *secrets: str) -> None:
    text = json.dumps(payload)
    home = str(Path.home())
    assert home not in text
    for secret in secrets:
        assert secret not in text
        assert secret not in text.lower()

    def walk(value: object) -> None:
        if isinstance(value, str):
            assert not value.startswith(("/", "\\"))
            assert not (len(value) > 2 and value[1] == ":" and value[0].isalpha())
            assert home not in value
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(payload)


def _versions_without_schema(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if key != "schema"}


def _run_cli(
    *args: str, cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged["PYTHONPATH"] = os.pathsep.join(
        [str(_ROOT / "src"), merged.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, "-m", "chirp.cli", *args],
        cwd=cwd,
        env=merged,
        capture_output=True,
        text=True,
        check=False,
    )


def _register(monkeypatch: pytest.MonkeyPatch, app: App, directory: Path, name: str) -> str:
    module = types.ModuleType(name)
    module_file = directory / "app.py"
    module_file.write_text("# agent context fixture\n", encoding="utf-8")
    module.__file__ = str(module_file)
    module.app = app  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, name, module)
    return f"{name}:app"


@pytest.mark.issue(1111)
def test_version_json_matches_human_report(capsys: pytest.CaptureFixture[str]) -> None:
    _invoke(["--version"])
    human = capsys.readouterr().out
    _invoke(["--version", "--json"])
    flagged = capsys.readouterr().out
    _invoke(["--json", "-V"])
    reversed_flags = capsys.readouterr().out

    parsed = _parse_human(human)
    document = json.loads(flagged)
    assert json.loads(reversed_flags) == document
    assert list(document)[: len(_VERSION_KEYS)] == list(_VERSION_KEYS)
    assert document["schema"] == "chirp.version/1"
    assert document["chirp"] == parsed["chirp"]
    assert document["kida"] == parsed["kida"]
    assert document["pounce"] == parsed["pounce"]
    assert document["python"] == parsed["python"]
    assert document["dialect_id"] == parsed["dialect"]
    assert document["dialect_digest"] is None
    assert document.get("metadata_missing", []) == parsed["missing"]
    assert isinstance(document["free_threaded"], bool)
    gil_enabled = getattr(sys, "_is_gil_enabled", None)
    if callable(gil_enabled):
        assert document["free_threaded"] is not gil_enabled()
    assert human.strip() == version_report()


@pytest.mark.issue(1111)
def test_dialect_digest_stays_null_until_kida_publishes_one() -> None:
    version_source = (_ROOT / "src" / "chirp" / "cli" / "_version.py").read_text(encoding="utf-8")
    context_source = (_ROOT / "src" / "chirp" / "cli" / "_agent_context.py").read_text(
        encoding="utf-8"
    )
    assert "hashlib" not in version_source
    assert "hashlib" not in context_source
    assert version_facts().dialect_digest is None
    assert version_document()["dialect_id"] == "kida-1"


@pytest.mark.issue(1111)
def test_published_kida_dialect_is_copied(monkeypatch: pytest.MonkeyPatch) -> None:
    import kida

    monkeypatch.setattr(kida, "dialect_id", "kida-test", raising=False)
    monkeypatch.setattr(kida, "dialect_digest", "digest-from-kida", raising=False)

    facts = version_facts()
    report = version_report(facts)
    document = version_document(facts)

    assert facts.dialect_id == "kida-test"
    assert facts.dialect_digest == "digest-from-kida"
    assert "dialect kida-test" in report
    assert document["dialect_digest"] == "digest-from-kida"
    assert _parse_human(report)["dialect"] == "kida-test"


@pytest.mark.issue(1111)
def test_dev_sentinel_marks_missing_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    from chirp.cli import _version

    original = _version._package_version

    def wrapped(dist_name: str, module_name: str) -> tuple[str, bool]:
        if dist_name == "bengal-pounce":
            return "0.0.0-dev", True
        return original(dist_name, module_name)

    monkeypatch.setattr(_version, "_package_version", wrapped)
    facts = version_facts()
    report = version_report(facts)
    document = version_document(facts)
    parsed = _parse_human(report)

    assert "bengal-pounce 0.0.0-dev [metadata missing]" in report
    assert document["pounce"] == "0.0.0-dev"
    assert "pounce" in document["metadata_missing"]
    assert parsed["pounce"] == "0.0.0-dev"
    assert "pounce" in parsed["missing"]


@pytest.mark.issue(1111)
def test_scaffold_agent_context_is_schema_valid_and_redacted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chirp.cli.templates.scaffold import AGENTS_MD

    assert "chirp inspect app:app --agent-context --json" in AGENTS_MD
    assert "Do not guess Jinja" in AGENTS_MD

    monkeypatch.chdir(tmp_path)
    _invoke(["new", "myapp"])
    project = tmp_path / "myapp"
    guidance = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "chirp inspect app:app --agent-context --json" in guidance

    result = _run_cli(
        "inspect",
        "app:app",
        "--agent-context",
        "--json",
        cwd=project,
        env={"CHIRP_SECRET_KEY": _SECRET},
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    _assert_context_shape(payload)
    _assert_public_text(payload, _SECRET, "change-me-before-deploying")
    assert payload["versions"] == _versions_without_schema(version_document())
    assert payload["truncated"] is False
    roots = {(row["id"], row["path"]) for row in payload["template_roots"]}
    assert ("app", "pages") in roots
    assert ("app", "templates") in roots
    panel = _component(payload, "panel")
    assert panel["root"] == "app"
    assert panel["template"] == "components/chrome/panel.html"
    _assert_row_snippets(panel, payload)
    assert [param["name"] for param in panel["params"]] == ["title", "heading_id"]
    expected_keys = list(_ROW_KEYS) if "snippets" not in panel else [*_ROW_KEYS, "snippets"]
    assert list(panel) == expected_keys


@pytest.mark.issue(1111)
def test_example_app_agent_context_hides_paths_and_secrets() -> None:
    example = _ROOT / "examples" / "standalone" / "kanban"
    result = _run_cli(
        "inspect",
        "app:app",
        "--json",
        cwd=example,
        env={"SESSION_SECRET_KEY": _SECRET, "CHIRP_SECRET_KEY": _SECRET},
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    _assert_context_shape(payload)
    _assert_public_text(payload, _SECRET, "dev-only-not-for-production")
    card = _component(payload, "task_card")
    assert card["root"] == "app"
    assert card["template"] == "components/_card.html"
    assert ("app", "templates") in {(row["id"], row["path"]) for row in payload["template_roots"]}
    assert payload["versions"]["dialect_digest"] is None


@pytest.mark.issue(1111)
def test_app_and_chirp_ui_components_keep_distinct_roots(tmp_path: Path) -> None:
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "panel.html").write_text(
        "{% def panel(title) %}{{ title }}{% end %}\n",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text(
        "from pathlib import Path\n"
        "from chirp import App, AppConfig, use_chirp_ui\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "app = App(AppConfig(template_dir=ROOT / 'templates', static_dir=None))\n"
        "use_chirp_ui(app)\n",
        encoding="utf-8",
    )
    result = _run_cli(
        "inspect",
        "app:app",
        "--agent-context",
        "--json",
        cwd=tmp_path,
        env={"CHIRP_SECRET_KEY": _SECRET},
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    _assert_public_text(payload, _SECRET)
    panel = _component(payload, "panel")
    button = _component(payload, "copy_button", template="chirpui/copy_button.html")
    assert panel["root"] == "app"
    assert panel["template"] == "panel.html"
    assert button["root"] == "chirp-ui"
    assert button["template"] == "chirpui/copy_button.html"
    assert ("chirp-ui", "chirp_ui/templates") in {
        (row["id"], row["path"]) for row in payload["template_roots"]
    }
    assert panel["root"] != button["root"]
    _assert_row_snippets(panel, payload)
    _assert_row_snippets(button, payload)


@pytest.mark.issue(1111)
def test_catalog_import_and_call_are_copied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chirp.cli import _agent_context

    import_snippet = '{% from "panel.html" import panel %}'
    call_snippet = "{{ panel(title=...) }}"

    def fake_rows(_directory: Path) -> list[dict[str, Any]]:
        return [
            {
                "name": "panel",
                "template": "panel.html",
                "lineno": 3,
                "params": [
                    {
                        "name": "title",
                        "annotation": "str",
                        "has_default": False,
                        "required": True,
                    }
                ],
                "slots": [],
                "has_default_slot": False,
                "depends_on": ["user.name"],
                "vararg": None,
                "kwarg": None,
                "import": import_snippet,
                "call": call_snippet,
                "source_path": str(Path.home() / "secret.html"),
                "owner": "ignored",
            }
        ]

    monkeypatch.setattr(_agent_context, "load_catalog_rows", fake_rows)
    payload = _context_for_directory(tmp_path, monkeypatch)
    row = _component(payload, "panel")
    assert row["import"] == import_snippet
    assert row["call"] == call_snippet
    assert "snippets" not in row
    assert "source_path" not in row
    assert "owner" not in row
    assert payload["component_snippets"] == "kida"
    _assert_public_text(payload)


@pytest.mark.issue(1111)
def test_absolute_paths_and_secrets_are_scrubbed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chirp.cli import _agent_context

    home_path = str(Path.home() / "private" / "component.html")
    monkeypatch.setenv("CHIRP_SECRET_KEY", _SECRET)

    def fake_rows(_directory: Path) -> list[dict[str, Any]]:
        return [
            {
                "name": "panel",
                "template": home_path,
                "lineno": 1,
                "params": [],
                "slots": [],
                "has_default_slot": False,
                "depends_on": [home_path],
                "vararg": None,
                "kwarg": None,
                "import": '{% from "panel.html" import panel %}',
                "call": _SECRET,
                "source_path": home_path,
            }
        ]

    monkeypatch.setattr(_agent_context, "load_catalog_rows", fake_rows)
    payload = _context_for_directory(tmp_path, monkeypatch)
    text = json.dumps(payload)
    assert _SECRET not in text
    assert str(Path.home()) not in text
    assert home_path not in text
    assert "source_path" not in text
    row = _component(payload, "panel")
    assert row["template"] == "<redacted>"
    assert row["call"] == "<redacted>"
    assert all("<redacted>" in item or item == "<redacted>" for item in row["depends_on"])


@pytest.mark.issue(1111)
def test_component_catalog_truncates_deterministically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chirp.cli import _agent_context

    monkeypatch.setattr(_agent_context, "COMPONENT_LIMIT", 2)

    def fake_rows(_directory: Path) -> list[dict[str, Any]]:
        return [
            {
                "name": f"item-{index}",
                "template": "widgets.html",
                "lineno": index,
                "params": [],
                "slots": [],
                "has_default_slot": False,
                "depends_on": [],
                "vararg": None,
                "kwarg": None,
            }
            for index in (3, 1, 2)
        ]

    monkeypatch.setattr(_agent_context, "load_catalog_rows", fake_rows)
    payload = _context_for_directory(tmp_path, monkeypatch)
    assert payload["truncated"] is True
    assert [row["name"] for row in payload["components"]] == ["item-1", "item-2"]
    assert all(row["snippets"] == "unavailable" for row in payload["components"])


def _context_for_directory(directory: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    from chirp.cli._agent_context import collect_agent_context

    templates = directory / "templates"
    templates.mkdir(exist_ok=True)
    (templates / "panel.html").write_text(
        "{% def panel(title) %}{{ title }}{% end %}\n", encoding="utf-8"
    )
    app = App(AppConfig(template_dir=templates, static_dir=None))
    app_import = _register(monkeypatch, app, directory, "agent_context_fixture")
    result = collect_agent_context(app_import, json_output=True)
    assert result.exit_code == 0
    return json.loads(result.terminal_text)


def _assert_context_shape(payload: dict[str, Any]) -> None:
    assert list(payload) == list(_CONTEXT_KEYS)
    assert payload["schema"] == "chirp.agent-context/1"
    assert payload["versions"]["dialect_digest"] is None
    assert payload["versions"]["dialect_id"]
    order = [
        (row["root"], row["template"], row["name"], row["lineno"]) for row in payload["components"]
    ]
    assert order == sorted(order)


def _assert_row_snippets(row: dict[str, Any], payload: dict[str, Any]) -> None:
    """Rows follow the installed Kida catalog: snippets from Kida 0.13.1, else unavailable."""
    from chirp.cli._agent_context import catalog_exposes_snippets

    if catalog_exposes_snippets():
        assert payload["component_snippets"] == "kida"
        assert "snippets" not in row
        assert isinstance(row["import"], str)
        assert row["import"]
        assert isinstance(row["call"], str)
        assert row["call"]
    else:
        assert payload["component_snippets"] == "unavailable"
        assert row["import"] is None
        assert row["call"] is None
        assert row["snippets"] == "unavailable"


def _component(
    payload: dict[str, Any],
    name: str,
    *,
    template: str | None = None,
) -> dict[str, Any]:
    matches = [
        row
        for row in payload["components"]
        if row["name"] == name and (template is None or row["template"] == template)
    ]
    assert matches, name
    return matches[0]
