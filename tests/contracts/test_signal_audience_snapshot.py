"""Audience contract diagnostics use the freeze-compiled signal graph."""

from dataclasses import replace

from chirp import App
from chirp.config import AppConfig
from chirp.contracts import Severity, check_hypermedia_surface


def _app(tmp_path):
    (tmp_path / "page.html").write_text("<main>Signals</main>", encoding="utf-8")
    app = App(AppConfig(template_dir=tmp_path, skip_contract_checks=True))
    app.route("/", template="page.html")(lambda: "ok")
    return app


async def _source():
    yield "ready"


def _scope_issues(app):
    return [
        issue for issue in check_hypermedia_surface(app).issues if issue.category == "signal_scope"
    ]


def test_audience_diagnostics_use_frozen_graph_after_registry_removed(tmp_path):
    app = _app(tmp_path)
    app.signal("private", audience="session")(_source)
    app.signal("public")(_source)
    app.signal("other_public")(_source)
    app.derived("private_view", on=("private",))(lambda value: value)
    app.derived("public_view", on=("public", "other_public"))(lambda a, b: a)
    app.derived("mixed", on=("private", "public"))(lambda a, b: a)
    # "mixed" is already session-scoped when it becomes another producer's dependency.
    app.derived("transitive_only", on=("mixed",))(lambda value: value)
    app.derived("mixed_derived", on=("private_view", "public_view"))(lambda a, b: a)
    app.freeze()
    app._mutable_state.signal_registry = None

    scope, mixed, mixed_derived = _scope_issues(app)
    assert scope.severity is Severity.ERROR
    assert scope.message.startswith(
        "Session-scoped signal(s) (mixed, mixed_derived, private, private_view, transitive_only) "
        "require SessionMiddleware and SessionSignalMiddleware"
    )
    for warning, name in ((mixed, "mixed"), (mixed_derived, "mixed_derived")):
        assert warning.severity is Severity.WARNING
        assert warning.message.startswith(
            f"Derived signal '{name}' depends on both global and session-scoped signals."
        )


def test_empty_frozen_graph_ignores_later_registry(tmp_path):
    app = _app(tmp_path)
    app.freeze()

    later = App(AppConfig(skip_contract_checks=True))
    later.signal("later_private", audience="session")(_source)
    later.signal("later_public")(_source)
    later.derived("later_mixed", on=("later_private", "later_public"))(lambda a, b: a)
    app._mutable_state.signal_registry = later._mutable_state.signal_registry

    assert _scope_issues(app) == []


def test_absent_frozen_graph_ignores_live_registry(tmp_path, monkeypatch):
    app = _app(tmp_path)
    app.signal("private", audience="session")(_source)
    app.signal("public")(_source)
    app.derived("mixed", on=("private", "public"))(lambda a, b: a)
    snapshot = app._contract_check_snapshot()
    monkeypatch.setattr(
        App, "_contract_check_snapshot", lambda self: replace(snapshot, _signal_graph=None)
    )

    assert _scope_issues(app) == []
