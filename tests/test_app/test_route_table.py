"""Route discovery and serving share ordering, validation and route declarations."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from chirp import App, AppConfig
from chirp.app.diagnostics import route_table
from chirp.errors import ConsumedAppError
from chirp.settings import SettingSpec


def test_cold_inspection_and_freeze_materialize_domains_once() -> None:
    app = App(AppConfig(debug=True, skip_contract_checks=True))
    calls = []

    class Domain:
        def register(self, target: App) -> None:
            calls.append(target)

            @target.route("/notes/{id:int}", methods=["POST", "GET"], name="note")
            def note(id: int):
                return str(id)

    app.register_domain(Domain())
    app.register_setting(SettingSpec(name="channels", dotted_key="ui.channels", default=False))

    def inspect(_: int) -> tuple[str, ...]:
        routes = route_table(app, discover=True)
        assert routes is not None
        return tuple(route.path for route in routes)

    with ThreadPoolExecutor(max_workers=4) as pool:
        previews = list(pool.map(inspect, range(8)))
    assert calls == [app]
    assert all(paths == previews[0] for paths in previews)
    assert set(previews[0]) == {
        "/notes/{id:int}",
        "/_frag/{path:path}",
        "/__chirp__/dev-reload",
        "/_chirp/live",
    }
    assert route_table(app) is None

    app.freeze()
    published = route_table(app)
    assert published is not None
    assert tuple(route.path for route in published) == previews[0]
    assert route_table(app, discover=True) is published
    assert calls == [app]


def test_new_registrations_are_visible_after_a_cold_listing() -> None:
    app = App()
    before = route_table(app, discover=True)

    @app.route("/late")
    def late():
        return "ok"

    app.freeze()
    after = route_table(app)
    assert before is not None
    assert after is not None
    assert "/late" not in [r.path for r in before]
    assert "/late" in [r.path for r in after]


def test_cold_inspection_rejects_consumed_subapp() -> None:
    child = App()
    App().mount_app("/child", child)
    with pytest.raises(ConsumedAppError, match="/child"):
        route_table(child, discover=True)
