"""Declared Alpine islands: registration, limits, serving, injection, reload persistence."""

import json
import shutil
import subprocess

import pytest

from chirp import App
from chirp.config import AppConfig
from chirp.ext.alpine_islands import (
    LIMITS,
    AlpineIslands,
    IslandSpec,
    IslandSpecError,
    validate_spec,
)
from chirp.testing import TestClient


def counter(**over):
    config = {
        "fields": {"n": ["int", 0, 10], "note": ["str", 20], "open": ["bool"]},
        "init": {"n": 0, "note": "", "open": False},
        "handlers": {
            "h0": {"do": "increment", "field": "n", "by": 1},
            "h1": {"do": "set", "field": "note", "from": "value"},
            "h2": {"do": "toggle", "field": "open"},
            "h3": {"do": "undo"},
            "h4": {"do": "reset"},
        },
        "getters": {"g0": ["not", "open"], "g1": ["class", "active", "open", False]},
        "history": {"of": "note", "depth": 3},
        "keep": "tab",
        "version": "v1",
        "seeded": ["note"],
    }
    config.update(over)
    return IslandSpec("counter", config, source="page.plume")


class TestValidateSpec:
    def test_good_spec_has_no_problems(self) -> None:
        assert validate_spec(counter()) == []

    @pytest.mark.parametrize(
        ("over", "needle"),
        [
            (
                {"fields": {f"f{i}": ["bool"] for i in range(LIMITS["fields"] + 1)}},
                "state fields, the limit",
            ),
            (
                {"handlers": {f"h{i}": {"do": "reset"} for i in range(LIMITS["handlers"] + 1)}},
                "handlers, the limit",
            ),
            ({"handlers": {"h0": {"do": "eval", "field": "n"}}}, "is not one of"),
            ({"handlers": {"h0": {"do": "set", "field": "n", "to": 99}}}, "fits its type"),
            (
                {"handlers": {"h0": {"do": "set", "field": "note", "from": "innerHTML"}}},
                "not allowed",
            ),
            ({"handlers": {"h0": {"do": "toggle", "field": "n"}}}, "bool field"),
            ({"handlers": {"h0": {"do": "undo"}}, "history": None}, "needs a history"),
            ({"history": {"of": "note", "depth": LIMITS["history_depth"] + 1}}, "history must be"),
            ({"getters": {"g0": ["call", "alert"]}}, "is not allowed"),
            ({"getters": {"g0": ["not", "window"]}}, "is not allowed"),
            ({"keep": "forever"}, "keep must be"),
            ({"init": {"n": 50, "note": "", "open": False}}, "does not fit"),
            ({"script": "alert(1)"}, "unknown key"),
        ],
    )
    def test_closed_vocabulary_and_limits(self, over, needle) -> None:
        spec = counter(**over)
        if over.get("history", 0) is None:
            spec = IslandSpec("counter", {k: v for k, v in spec.config.items() if k != "history"})
        problems = validate_spec(spec)
        assert any(needle in p for p in problems), problems

    @pytest.mark.parametrize(
        "over",
        [
            {"init": None},
            {"handlers": []},
            {"handlers": {"h0": {"do": "set", "field": [], "from": "value"}}},
            {"handlers": {"h0": {"do": "increment", "field": "n", "by": float("nan")}}},
            {"getters": {"g0": ["not", {}]}},
            {"history": {"of": [], "depth": 2}},
            {"history": {"of": "note", "depth": True}},
            {"seeded": [[]]},
        ],
    )
    def test_malformed_data_raises_an_island_diagnostic(self, over) -> None:
        with pytest.raises(IslandSpecError, match="counter"):
            AlpineIslands([counter(**over)])

    def test_str_needs_a_bounded_length(self) -> None:
        spec = IslandSpec("x", {"fields": {"t": ["str", LIMITS["str_max"] + 1]}, "init": {"t": ""}})
        assert validate_spec(spec)

    def test_increment_needs_bounds(self) -> None:
        spec = IslandSpec(
            "x",
            {
                "fields": {"n": ["int", None, None]},
                "init": {"n": 0},
                "handlers": {"h0": {"do": "increment", "field": "n"}},
            },
        )
        assert any("both bounds" in p for p in validate_spec(spec))

    def test_bad_name(self) -> None:
        assert validate_spec(IslandSpec("Bad-Name", counter().config))


class TestRegistry:
    def test_duplicate_name_raises(self) -> None:
        islands = AlpineIslands([counter()])
        with pytest.raises(IslandSpecError, match="registered twice"):
            islands.add(counter())

    def test_invalid_spec_raises_and_registers_nothing(self) -> None:
        islands = AlpineIslands()
        with pytest.raises(IslandSpecError):
            islands.add(counter(keep="forever"))
        assert islands.islands == ()

    def test_script_carries_declarations_as_json_only(self) -> None:
        script = AlpineIslands([counter()]).script()
        assert "window.ChirpIslands.define(" in script
        payload = script.rsplit("window.ChirpIslands.define(", 1)[1].rsplit(");", 1)[0]
        assert json.loads(payload)["counter"]["keep"] == "tab"
        assert "eval(" not in script
        assert "new Function" not in script

    def test_script_escapes_closing_tags(self) -> None:
        spec = counter(init={"n": 0, "note": "</script>", "open": False})
        assert "</script>" not in AlpineIslands([spec]).script()

    def test_etag_changes_with_declarations(self) -> None:
        a = AlpineIslands([counter()]).etag()
        b = AlpineIslands([counter(version="v2")]).etag()
        assert a != b


def page_app(islands: AlpineIslands, **config) -> App:
    app = App(config=AppConfig(alpine=True, **config))
    app.mount("/", islands)

    @app.route("/")
    def index():
        return '<html><body><div x-data="plume_counter"></div></body></html>'

    return app


class TestServing:
    async def test_script_route_and_injection(self) -> None:
        islands = AlpineIslands([counter()])
        async with TestClient(page_app(islands)) as client:
            page = await client.get("/")
            assert 'data-chirp="alpine-islands"' in page.text
            assert '<script src="/_chirp/alpine-islands.js?v=' in page.text
            js = await client.get("/_chirp/alpine-islands.js")
            assert js.status == 200
            assert "ChirpIslands" in js.text
            etag = {str(k).lower(): v for k, v in js.headers}.get("etag")
            assert etag == islands.etag()
            again = await client.get("/_chirp/alpine-islands.js", headers={"If-None-Match": etag})
            assert again.status == 304

    async def test_not_injected_into_fragments(self) -> None:
        async with TestClient(page_app(AlpineIslands([counter()]))) as client:
            frag = await client.get("/", headers={"HX-Request": "true"})
            assert "alpine-islands" not in frag.text

    async def test_no_islands_no_injection(self) -> None:
        async with TestClient(page_app(AlpineIslands())) as client:
            page = await client.get("/")
            assert "alpine-islands" not in page.text

    async def test_nonce_on_tag_when_csp_nonce_on(self) -> None:
        tag = AlpineIslands([counter()]).script_tag("abc123")
        assert 'nonce="abc123"' in tag


class TestContractCheck:
    def test_alpine_off_is_an_error(self, capsys) -> None:
        app = App(config=AppConfig(alpine=False))
        app.mount("/", AlpineIslands([counter()]))
        with pytest.raises(SystemExit) as error:
            app.check()
        assert error.value.code == 1
        assert "Alpine is off" in capsys.readouterr().out

    def test_alpine_on_is_clean(self) -> None:
        page_app(AlpineIslands([counter()])).check()

    def test_mounted_script_matches_the_version_in_subsequent_pages(self) -> None:
        values = {"n": 0, "note": "", "open": False}
        islands = AlpineIslands([counter(init=values)])
        page_app(islands)
        original = islands.script_tag()
        values["n"] = 5
        assert islands.script_tag() == original
        with pytest.raises(IslandSpecError, match="before mounting"):
            islands.add(IslandSpec("another", counter().config))


_NODE_HARNESS = r"""
const vm = require("vm");
const script = require("fs").readFileSync(0, "utf8");
const storage = new Map();
function run(seedNote) {
  const listeners = {};
  const registered = {};
  const sessionStorage = {
    getItem: k => storage.has(k) ? storage.get(k) : null,
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: k => storage.delete(k),
  };
  const window = {
    sessionStorage, console,
    addEventListener: () => {}, removeEventListener: () => {},
  };
  const document = {
    addEventListener: (n, f) => { (listeners[n] = listeners[n] || []).push(f); },
    querySelectorAll: () => [], documentElement: { classList: { add() {} } },
    dispatchEvent() {},
  };
  const ctx = { window, document, TextEncoder, location: { pathname: "/notes/a" }, setTimeout, clearTimeout, CustomEvent: function () {}, JSON, Math, Number, Object, isFinite };
  vm.createContext(ctx);
  vm.runInContext(script, ctx);
  window.Alpine = { data: (n, f) => { registered[n] = f; } };
  (listeners["alpine:init"] || []).forEach(f => f());
  const watchers = {};
  const c = registered["plume_counter"]();
  c.$el = { getAttribute: n => (n === "data-plume-seed-note" ? seedNote : null), setAttribute() {} };
  c.$watch = (n, f) => { watchers[n] = f; };
  c.init();
  c.state = window.ChirpState;
  return c;
}
const out = {};
storage.set("chirp:state:v1:island:counter", JSON.stringify({ v: "v1", s: "invalid" }));
let a = run("from server");
out.seeded = a.note;
out.oversize = a.state.save("large", "é".repeat(1100));
a.h0(); a.h0(); a.h0();
a.h1({ target: { value: "draft one" } });
a.h1({ target: { value: "x".repeat(50) } });
out.truncated = a.note.length;
a.h3();
out.undone = a.note;
out.canUndo = a.can_undo;
for (let i = 0; i < 20; i++) a.h0();
out.clamped = a.n;
a.h2();
out.notOpen = a.g0;
out.cls = a.g1;
a._save();
let b = run("from server");
out.restoredN = b.n; out.restoredNote = b.note; out.restoredOpen = b.open;
storage.set("chirp:state:v1:island:counter", JSON.stringify({ v: "v1", s: { n: 999, note: 5, open: "yes" } }));
let c2 = run("seed");
out.tamperedN = c2.n; out.tamperedNote = c2.note; out.tamperedOpen = c2.open;
storage.set("chirp:state:v1:island:counter", JSON.stringify({ v: "old", s: { n: 7 } }));
out.versionDropped = run("seed").n;
c2.h4();
out.reset = [c2.n, c2.note];
process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_runtime_persists_across_a_full_reload() -> None:
    script = AlpineIslands([counter()]).script()
    proc = subprocess.run(
        [shutil.which("node") or "", "-e", _NODE_HARNESS],
        input=script,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["seeded"] == "from server"
    assert out["oversize"] is False
    assert out["truncated"] == 20
    assert out["undone"] == "draft one"
    assert out["canUndo"] is True
    assert out["clamped"] == 10
    assert out["notOpen"] is False
    assert out["cls"] == {"active": True}
    assert (out["restoredN"], out["restoredNote"], out["restoredOpen"]) == (10, "draft one", True)
    # tampered storage is re-checked: numbers clamp, wrong types are ignored
    assert out["tamperedN"] == 10
    assert out["tamperedNote"] == "seed"
    assert out["tamperedOpen"] is False
    assert out["versionDropped"] == 0
    assert out["reset"] == [0, ""]
