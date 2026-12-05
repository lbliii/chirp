"""Context diagnostics use the provider types captured for each check."""

from pathlib import Path

import pytest

from chirp import App, AppConfig, Severity
from chirp.contracts import check_hypermedia_surface


@pytest.mark.parametrize("registered", [True, False])
def test_context_checks_use_captured_provider_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registered: bool
) -> None:
    pages = tmp_path / "pages"
    child = pages / "nested"
    child.mkdir(parents=True)
    (pages / "_context.py").write_text(
        "def context(service: str, missing: int) -> dict:\n    return {}\n"
    )
    (child / "_context.py").write_text("def context() -> dict:\n    return {}\n")
    for directory in (pages, child):
        (directory / "page.py").write_text("def get():\n    return 'ok'\n")
        (directory / "page.html").write_text("<p>ok</p>")

    app = App(AppConfig(template_dir=str(pages), skip_contract_checks=True))
    if registered:
        app.provide(str, lambda: pytest.fail("Checking a type must not invoke its factory"))
    app.mount_pages(str(pages))
    snapshot = app._contract_check_snapshot()

    # Make the live registry disagree with the captured registrations in both directions.
    app._mutable_state.providers.clear()
    app._mutable_state.providers[int] = lambda: 1
    monkeypatch.setattr(App, "_contract_check_snapshot", lambda self: snapshot)
    issues = check_hypermedia_surface(app).issues

    for route, category, severity in (
        ("/", "route_contract", Severity.INFO),
        ("/nested", "context_cascade", Severity.WARNING),
    ):
        relevant = [
            issue for issue in issues if issue.route == route and issue.category == category
        ]
        missing = [issue for issue in relevant if "param 'missing'" in issue.message]
        assert len(missing) == 1
        assert missing[0].severity == severity
        assert "provider" in missing[0].message
        service = [issue for issue in relevant if "param 'service'" in issue.message]
        assert len(service) == (0 if registered else 1)
        if service:
            assert service[0].severity == severity

    assert isinstance(snapshot.provider_types, frozenset)
    assert snapshot.provider_types == ({str} if registered else set())
