"""Kida 0.9 static analysis surfaced through app.check()."""

from chirp import App
from chirp.config import AppConfig
from chirp.contracts import Severity, check_hypermedia_surface


def test_safe_filter_without_reason_surfaces_escape_warning(tmp_path):
    (tmp_path / "page.html").write_text("{{ html | safe }}")
    app = App(AppConfig(template_dir=str(tmp_path)))

    @app.route("/")
    async def home():
        return "ok"

    result = check_hypermedia_surface(app)

    issues = [i for i in result.issues if i.category == "template_escape"]
    assert len(issues) == 1
    assert issues[0].severity == Severity.WARNING
    assert "|safe marks output as trusted markup" in issues[0].message
    assert issues[0].template == "page.html"
    assert "K-ESC-002" in (issues[0].details or "")
    assert 'safe(reason="...")' in (issues[0].details or "")


def test_sensitive_context_path_surfaces_privacy_warning(tmp_path):
    (tmp_path / "page.html").write_text("{{ user.password }}")
    app = App(AppConfig(template_dir=str(tmp_path)))

    @app.route("/")
    async def home():
        return "ok"

    result = check_hypermedia_surface(app)

    issues = [i for i in result.issues if i.category == "template_privacy"]
    assert len(issues) == 1
    assert issues[0].severity == Severity.WARNING
    assert "user.password" in issues[0].message
    assert issues[0].template == "page.html"
    assert "K-PRI-001" in (issues[0].details or "")


def test_dotted_context_contract_reports_missing_path(tmp_path):
    (tmp_path / "page.html").write_text("{{ page.title }} {{ user.name }}")
    app = App(AppConfig(template_dir=str(tmp_path)))
    app.set_contract_check_data(
        "template_context_contracts",
        {"page.html": {"provided": {"page.title"}}},
    )

    @app.route("/")
    async def home():
        return "ok"

    result = check_hypermedia_surface(app)

    issues = [i for i in result.issues if i.category == "template_context"]
    assert len(issues) == 1
    assert issues[0].severity == Severity.ERROR
    assert "user.name" in issues[0].message
    assert issues[0].template == "page.html"
    assert "K-CTX-001" in (issues[0].details or "")


def test_dotted_context_contract_allows_optional_paths(tmp_path):
    (tmp_path / "page.html").write_text("{{ page.title }} {{ user.name }}")
    app = App(AppConfig(template_dir=str(tmp_path)))
    app.set_contract_check_data(
        "template_context_contracts",
        {
            "page.html": {
                "provided": {"page.title"},
                "optional": {"user.name"},
            }
        },
    )

    @app.route("/")
    async def home():
        return "ok"

    result = check_hypermedia_surface(app)

    assert [i for i in result.issues if i.category == "template_context"] == []


def test_literal_attributes_feed_hx_target_validation(tmp_path):
    (tmp_path / "page.html").write_text('<button hx-target="#missing">Save</button>')
    app = App(AppConfig(template_dir=str(tmp_path)))

    @app.route("/")
    async def home():
        return "ok"

    result = check_hypermedia_surface(app)

    issues = [i for i in result.issues if i.category == "hx-target"]
    assert len(issues) == 1
    assert issues[0].severity == Severity.WARNING
    assert "missing" in issues[0].message


def test_compiled_tree_diagnostics_across_cache_and_preservation(tmp_path):
    from kida import DictLoader, Environment
    from kida.bytecode_cache import BytecodeCache

    source = (
        "{% def badge(count: int) %}{{ count }}{% end %}\n"
        '{{ badge(typo=1) }} {{ badge(count="x") }}\n'
        "{% block page_root %}{% set local=3 %}{% block nested %}{{ local }}{% end %}{% end %}\n"
        "{% block aside %}aux{% end %}"
    )
    for preserve in (True, False):
        cache = BytecodeCache(tmp_path / str(preserve))
        for _ in range(2):  # First compile, then reload bytecode in a fresh environment.
            env = Environment(
                loader=DictLoader({"page.html": source}),
                preserve_ast=preserve,
                bytecode_cache=cache,
            )
            app = App(AppConfig(skip_contract_checks=True), kida_env=env)
            app.route("/", template="page.html")(lambda: "ok")
            app._mutable_state.page_templates.add("page.html")
            app._mutable_state.page_leaf_templates.add("page.html")
            result = check_hypermedia_surface(app)
            issues = [
                i
                for i in result.issues
                if i.category in {"component", "unreachable_block", "fragment_scope"}
            ]
            if preserve:
                assert [(i.category, i.severity, i.template) for i in issues] == [
                    ("unreachable_block", Severity.WARNING, "page.html"),
                    ("fragment_scope", Severity.WARNING, "page.html"),
                    ("component", Severity.ERROR, "page.html"),
                    ("component", Severity.ERROR, "page.html"),
                ]
                assert "typo" in issues[2].message
                assert "passes str" in issues[3].message
                assert all("line 2, column" in i.details for i in issues[2:])
            else:
                assert issues == []
            assert result.component_calls_validated == (2 if preserve else 0)


def test_inherited_context_reports_missing_parent_read_but_not_overridden_block(tmp_path):
    (tmp_path / "base.html").write_text(
        "{% block heading %}{{ headline }}{% end %}{% block body %}{{ obsolete }}{% end %}"
    )
    (tmp_path / "page.html").write_text(
        '{% extends "base.html" %}{% block body %}{{ article }}{% end %}'
    )
    app = App(AppConfig(template_dir=str(tmp_path)))
    app.set_contract_check_data(
        "template_context_contracts", {"page.html": {"provided": {"article"}}}
    )

    @app.route("/")
    async def home():
        return "ok"

    result = check_hypermedia_surface(app)
    issues = [i for i in result.issues if i.category == "template_context"]
    assert len(issues) == 1
    assert "'headline'" in issues[0].message
    assert issues[0].template == "page.html"
