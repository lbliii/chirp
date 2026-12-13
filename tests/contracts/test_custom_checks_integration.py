"""Integration tests: custom contract checks with mounted pages."""

from pathlib import Path

from chirp import App, AppConfig
from chirp.app.state import ContractCheckSnapshot
from chirp.contracts import CheckResult, ContractIssue, Severity, check_hypermedia_surface


class TestMountedPagesWithCustomCheck:
    """Custom checks work alongside built-in checks in a mounted-pages app."""

    def test_custom_check_runs_with_mounted_pages(self, tmp_path: Path) -> None:
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        (pages_dir / "page.py").write_text("def get(): return {}")
        (pages_dir / "page.html").write_text("<html><body>hello</body></html>")

        app = App(AppConfig(template_dir=str(pages_dir), debug=True))
        app.mount_pages(str(pages_dir))

        seen_templates: dict[str, str] = {}

        def audit_check(snapshot: ContractCheckSnapshot, result: CheckResult) -> None:
            seen_templates.update(snapshot.template_sources)
            result.issues.append(
                ContractIssue(
                    severity=Severity.INFO,
                    category="audit",
                    message="Audit check ran.",
                )
            )

        app.register_contract_check(audit_check)
        result = check_hypermedia_surface(app)

        # Custom check ran and produced its issue
        audit_issues = [i for i in result.issues if i.category == "audit"]
        assert len(audit_issues) == 1

        # Custom check received template sources from the mounted pages
        assert "page.html" in seen_templates

        # Built-in checks also ran (routes were checked)
        assert result.routes_checked >= 1

    def test_custom_check_with_extras_and_mounted_pages(self, tmp_path: Path) -> None:
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        (pages_dir / "page.py").write_text("def get(): return {}")
        (pages_dir / "page.html").write_text(
            "<html><body>{% block content %}hi{% end %}</body></html>"
        )

        app = App(AppConfig(template_dir=str(pages_dir), debug=True))
        app.mount_pages(str(pages_dir))

        required_blocks = {"content"}
        app.set_contract_check_data("required_blocks", required_blocks)

        def block_check(snapshot: ContractCheckSnapshot, result: CheckResult) -> None:
            required: set[str] = snapshot.extras.get("required_blocks", set())
            for name, source in snapshot.template_sources.items():
                for block in required:
                    if f"{{% block {block} %}}" not in source:
                        result.issues.append(
                            ContractIssue(
                                severity=Severity.WARNING,
                                category="block_check",
                                message=f"Missing required block '{block}'",
                                template=name,
                            )
                        )

        app.register_contract_check(block_check)
        result = check_hypermedia_surface(app)

        # page.html has {% block content %}, so no warnings from it
        block_issues = [
            i for i in result.issues if i.category == "block_check" and i.template == "page.html"
        ]
        assert len(block_issues) == 0

    def test_failing_custom_check_does_not_break_builtins(self, tmp_path: Path) -> None:
        pages_dir = tmp_path / "pages"
        pages_dir.mkdir()
        (pages_dir / "page.py").write_text("def get(): return {}")
        (pages_dir / "page.html").write_text("<html><body>ok</body></html>")

        # debug=False to avoid the debug check runner calling sys.exit(1)
        # on the intentional ERROR from the crashing check.
        app = App(AppConfig(template_dir=str(pages_dir)))
        app.mount_pages(str(pages_dir))

        def crashing_check(snapshot: ContractCheckSnapshot, result: CheckResult) -> None:
            msg = "Integration crash"
            raise RuntimeError(msg)

        app.register_contract_check(crashing_check)
        result = check_hypermedia_surface(app)

        # The crash was captured as an ERROR issue
        errors = [i for i in result.issues if i.category == "plugin_check_error"]
        assert len(errors) == 1
        assert "crashing_check" in errors[0].message

        # Built-in checks still ran
        assert result.routes_checked >= 1
