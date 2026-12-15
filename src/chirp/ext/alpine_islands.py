"""Declared Alpine islands: register them once, serve one script, keep state across reloads.

An *island* is a small interactive section of a server-rendered page. It is
declared as data, never as code: a fixed list of typed state fields, a fixed
list of handlers drawn from a closed vocabulary, and hard limits. Chirp turns
every declaration into an ``Alpine.data`` component with one shared, generic
runtime, so no island ships an expression, a function or an inline script.

Typical use (Plume does this for you when a route tree declares islands)::

    from chirp import App, AppConfig
    from chirp.ext.alpine_islands import AlpineIslands, IslandSpec

    app = App(config=AppConfig(alpine=True))
    app.mount("/", AlpineIslands([
        IslandSpec("counter", {
            "fields": {"n": ["int", 0, 10]},
            "init": {"n": 0},
            "handlers": {"h0": {"do": "increment", "field": "n", "by": 1}},
            "keep": "tab",
        }),
    ]))

and in a template::

    <div x-data="plume_counter"><button x-on:click="h0"></button><output x-text="n"></output></div>

What ``register`` does:

* serves ``/_chirp/alpine-islands.js``: the runtime plus every declaration as
  JSON, with a content-hash ETag, same-origin, so a strict CSP needs neither
  ``unsafe-inline`` nor ``unsafe-eval`` (it works with ``alpine_csp=True``);
* injects the script into full pages before deferred Alpine starts,
  including a nonce when CSP nonces are on;
* registers a contract check: Alpine must be on and every declaration must stay
  inside the closed vocabulary and the limits.

Reload persistence (``keep = "tab"``): the runtime saves the island's fields to
``sessionStorage`` under ``chirp:state:v1:island:<name>[@<path>]`` when a field
changes (debounced) and on ``pagehide``, and restores them on init after a full
reload, Back, or re-entry in the same tab. Restored values are re-checked
against the declared types and clamped; a changed declaration (different
``version``) drops the old value; a value over ``persist_max_bytes`` is not
written. Without storage the island keeps state in memory for the page's life.
``window.ChirpState`` (load, save, clear) is the same store, so other per-tab
persistence (Plume's @keep) can share one key scheme.

Chirp injects the declarations before its deferred Alpine scan. If you supply
your own scripts, load the declarations before Alpine starts. If Alpine never
loads, the page gets the class
``chirp-islands-offline`` on <html> and keeps its server-rendered state.
"""

import hashlib
import html
import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["ACTIONS", "LIMITS", "AlpineIslands", "IslandSpec", "IslandSpecError", "validate_spec"]

NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
FIELD = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
CLASS_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")
_HANDLER = re.compile(r"^h[0-9]{1,2}$")
_GETTER = re.compile(r"^g[0-9]{1,2}$")
_RESERVED = frozenset({"init", "destroy", "reset", "can_undo", "can_redo"})

#: Hard limits. Plume applies the same numbers before anything reaches Chirp.
LIMITS: Mapping[str, int] = {
    "islands": 64,  # per app
    "fields": 8,  # per island
    "handlers": 8,  # per island
    "getters": 24,  # per island (negations and class bindings)
    "str_max": 2000,  # longest declared string
    "history_depth": 50,
    "persist_max_bytes": 2048,
    "script_max_bytes": 96_000,
}

ACTIONS = ("set", "toggle", "increment", "undo", "redo", "reset")
FROM = ("value", "checked", "offsetX", "offsetY")
KEEP = ("none", "tab")
KEY_BY = ("app", "path")


class IslandSpecError(ValueError):
    """A declaration is outside the closed vocabulary or over a limit."""


@dataclass(frozen=True, slots=True)
class IslandSpec:
    """One island. ``config`` is plain JSON data, see :func:``validate_spec``."""

    name: str
    config: Mapping[str, Any] = field(default_factory=dict)
    source: str | None = None  # where it was declared, for messages

    @property
    def component(self) -> str:
        return "plume_" + self.name


def _number(v: Any) -> bool:
    return (isinstance(v, int) and not isinstance(v, bool)) or (
        isinstance(v, float) and math.isfinite(v)
    )


def _fits(t: list[Any], v: Any) -> bool:
    kind = t[0]
    if kind == "bool":
        return isinstance(v, bool)
    if kind == "str":
        return isinstance(v, str) and len(v) <= t[1]
    if not _number(v) or (kind == "int" and not isinstance(v, int)):
        return False
    lo, hi = t[1], t[2]
    return (lo is None or v >= lo) and (hi is None or v <= hi)


def _type_ok(t: Any) -> bool:
    if not isinstance(t, list) or not t or t[0] not in ("str", "int", "float", "bool"):
        return False
    if t[0] == "str":
        return (
            len(t) == 2
            and isinstance(t[1], int)
            and not isinstance(t[1], bool)
            and 1 <= t[1] <= LIMITS["str_max"]
        )
    if t[0] in ("int", "float"):
        return (
            len(t) == 3
            and all(x is None or _number(x) for x in t[1:])
            and (None in t[1:] or t[1] <= t[2])
        )
    return len(t) == 1


def validate_spec(spec: IslandSpec) -> list[str]:
    """Problems with one declaration; empty when it is inside the vocabulary and limits."""
    p: list[str] = []
    c = spec.config
    n = spec.name
    if not isinstance(n, str) or not NAME.fullmatch(n):
        return [f"island name {n!r} must be lower_snake_case, at most 40 characters"]
    if not isinstance(c, Mapping):
        return [f"{n}: config must be a table"]
    allowed = {
        "fields",
        "init",
        "handlers",
        "getters",
        "history",
        "keep",
        "key_by",
        "version",
        "seeded",
    }
    p += [f"{n}: unknown key {k!r}" for k in c if k not in allowed]
    fields = c.get("fields")
    if not isinstance(fields, Mapping) or not fields:
        return [*p, f"{n}: fields must declare at least one state field"]
    if len(fields) > LIMITS["fields"]:
        p.append(f"{n}: {len(fields)} state fields, the limit is {LIMITS['fields']}")
    for f, t in fields.items():
        if (
            not isinstance(f, str)
            or not FIELD.fullmatch(f)
            or f in _RESERVED
            or _HANDLER.match(f)
            or _GETTER.match(f)
        ):
            p.append(f"{n}: field name {f!r} is not allowed")
        if not _type_ok(t):
            p.append(f'{n}.{f}: type must be ["str", max], ["int"|"float", min, max] or ["bool"]')
    if p:
        return p
    for key in ("init", "handlers", "getters"):
        if not isinstance(c.get(key, {}), Mapping):
            return [f"{n}: {key} must be a table"]
    init = c.get("init", {})
    for f, t in fields.items():
        if f not in init:
            p.append(f"{n}.{f}: init needs a start value")
        elif not _fits(t, init[f]):
            p.append(f"{n}.{f}: start value {init[f]!r} does not fit {t}")
    p += [f"{n}: init names undeclared field {f!r}" for f in init if f not in fields]
    hist = c.get("history")
    if hist is not None and (
        not isinstance(hist, Mapping)
        or not isinstance(hist.get("of"), str)
        or hist["of"] not in fields
        or not isinstance(hist.get("depth"), int)
        or isinstance(hist["depth"], bool)
        or not 1 <= hist["depth"] <= LIMITS["history_depth"]
    ):
        p.append(f"{n}: history must be {{of: <field>, depth: 1..{LIMITS['history_depth']}}}")
    handlers = c.get("handlers", {})
    if len(handlers) > LIMITS["handlers"]:
        p.append(f"{n}: {len(handlers)} handlers, the limit is {LIMITS['handlers']}")
    for h, eff in handlers.items():
        if not isinstance(h, str) or not _HANDLER.fullmatch(h) or not isinstance(eff, Mapping):
            p.append(f"{n}: handler {h!r} must be named h0..h99 and be a table")
            continue
        p += _check_handler(n, h, eff, fields, hist)
    getters = c.get("getters") or {}
    if len(getters) > LIMITS["getters"]:
        p.append(f"{n}: {len(getters)} bindings, the limit is {LIMITS['getters']}")
    names = set(fields) | {"can_undo", "can_redo"}
    for g, s in getters.items():
        ok = isinstance(g, str) and bool(_GETTER.fullmatch(g)) and isinstance(s, list) and bool(s)
        if ok and s[0] == "not":
            ok = len(s) == 2 and isinstance(s[1], str) and s[1] in names
        elif ok and s[0] == "class":
            ok = (
                len(s) == 4
                and isinstance(s[1], str)
                and bool(CLASS_NAME.match(s[1]))
                and isinstance(s[2], str)
                and s[2] in names
                and isinstance(s[3], bool)
            )
        else:
            ok = False
        if not ok:
            p.append(f"{n}: binding {g!r} {s!r} is not allowed")
    if c.get("keep", "none") not in KEEP:
        p.append(f"{n}: keep must be one of {', '.join(KEEP)}")
    if c.get("key_by", "app") not in KEY_BY:
        p.append(f"{n}: key_by must be one of {', '.join(KEY_BY)}")
    seeded = c.get("seeded", [])
    if not isinstance(seeded, list) or any(
        not isinstance(f, str) or f not in fields for f in seeded
    ):
        p.append(f"{n}: seeded must list declared fields")
    if not isinstance(c.get("version", ""), str):
        p.append(f"{n}: version must be a string")
    return p


def _check_handler(
    n: str, h: str, eff: Mapping[str, Any], fields: Mapping[str, Any], hist: Any
) -> list[str]:
    p: list[str] = []
    do = eff.get("do")
    if do not in ACTIONS:
        return [f"{n}.{h}: action {do!r} is not one of {', '.join(ACTIONS)}"]
    if any(not isinstance(key, str) for key in eff):
        return [f"{n}.{h}: action keys must be strings"]
    if "field" in eff and not isinstance(eff["field"], str):
        return [f"{n}.{h}: field must be a declared field name"]
    extra = set(eff) - {"do", "field", "to", "from", "by", "fields"}
    if extra:
        p.append(f"{n}.{h}: unknown keys {sorted(extra)}")
    if do in ("undo", "redo") and hist is None:
        p.append(f"{n}.{h}: {do} needs a history")
    if do == "set":
        if "fields" in eff or "from" in eff:
            targets = eff["fields"] if "fields" in eff else {eff.get("field"): eff.get("from")}
            if not isinstance(targets, Mapping) or not targets:
                p.append(f"{n}.{h}: fields must map state fields to sources")
            else:
                for f, src in targets.items():
                    if f not in fields or src not in FROM:
                        p.append(f"{n}.{h}: set {f!r} from {src!r} is not allowed")
        elif (
            eff.get("field") not in fields
            or "to" not in eff
            or not _fits(fields[eff["field"]], eff["to"])
        ):
            p.append(f"{n}.{h}: set needs a declared field and a 'to' that fits its type")
    if do == "toggle" and (eff.get("field") not in fields or fields[eff["field"]][0] != "bool"):
        p.append(f"{n}.{h}: toggle needs a bool field")
    if do == "increment":
        f = eff.get("field")
        by = eff.get("by", 1)
        if (
            f not in fields
            or fields[f][0] not in ("int", "float")
            or None in fields[f][1:]
            or not _number(by)
        ):
            p.append(f"{n}.{h}: increment needs a number field with both bounds and a number 'by'")
    return p


_RUNTIME = r"""/* chirp alpine-islands runtime: declared islands only, no expressions. */
(function () {
  "use strict";
  if (window.ChirpIslands) { return; }
  var PREFIX = "chirp:state:v1:";
  var MAX_BYTES = __MAX_BYTES__;
  var mem = {};
  var ss = null;
  try { ss = window.sessionStorage; ss.setItem(PREFIX + "probe", "1"); ss.removeItem(PREFIX + "probe"); } catch (e) { ss = null; }
  var warned = {};
  function warn(msg) { if (!warned[msg]) { warned[msg] = 1; if (window.console) { console.warn("[chirp islands] " + msg); } } }
  /* When Plume's keep runtime is on the page (plume/state-across-navigation), it owns the
     per-tab tier: same keys, same bounds. This store is the fallback for plain Chirp apps. */
  function keep() { var P = window.Plume; return P && P.keep && typeof P.keep.get === "function" ? P.keep : null; }
  var State = {
    load: function (key) {
      var k = keep(); if (k) { try { return k.get(key) || null; } catch (e) { return null; } }
      var raw = null;
      try { raw = ss ? ss.getItem(PREFIX + key) : (key in mem ? mem[key] : null); } catch (e) { raw = mem[key] || null; }
      if (raw == null) { return null; }
      try { return JSON.parse(raw); } catch (e) { return null; }
    },
    save: function (key, value) {
      var raw = JSON.stringify(value);
      if (new TextEncoder().encode(raw).byteLength > MAX_BYTES) { State.clear(key); warn(key + " is over " + MAX_BYTES + " bytes and was not kept"); return false; }
      var k = keep(); if (k) { try { k.put(key, value); } catch (e) {} return true; }
      try { if (ss) { ss.setItem(PREFIX + key, raw); } else { mem[key] = raw; } } catch (e) { mem[key] = raw; }
      return true;
    },
    clear: function (key) { var k = keep(); if (k) { try { k.remove(key); } catch (e) {} }
      try { if (ss) { ss.removeItem(PREFIX + key); } } catch (e) {} delete mem[key]; }
  };
  function fit(t, v) {
    var k = t[0];
    if (k === "bool") { return typeof v === "boolean" ? [true, v] : [false]; }
    if (k === "str") { return typeof v === "string" ? [true, v.length > t[1] ? Array.from(v).slice(0, t[1]).join("") : v] : [false]; }
    var n = typeof v === "number" ? v : (typeof v === "string" && v.trim() !== "" ? Number(v) : NaN);
    if (!isFinite(n)) { return [false]; }
    if (k === "int") { n = Math.round(n); }
    if (t[1] != null && n < t[1]) { n = t[1]; }
    if (t[2] != null && n > t[2]) { n = t[2]; }
    return [true, n];
  }
  function seedValue(t, s) { return t[0] === "bool" ? [true, s === "true" || s === "True" || s === "1"] : fit(t, s); }
  function read(e, src) {
    var el = e && e.target;
    if (src === "value") { return el ? el.value : undefined; }
    if (src === "checked") { return el ? !!el.checked : undefined; }
    return e ? e[src] : undefined;
  }
  function component(name, def) {
    var fields = def.fields, names = Object.keys(fields), hist = def.history || null;
    return function () {
      var obj = { _past: [], _future: [], _timer: 0, _save: null };
      names.forEach(function (n) { obj[n] = def.init[n]; });
      function key() {
        /* Plume keep's key format: plume:keep:1:<namespace>:<name>:<param>=<value> */
        var path = def.key_by === "path" ? "path=" + encodeURIComponent(location.pathname) : "";
        return keep() ? "plume:keep:1:island:" + name + ":" + path : "island:" + name + (path ? "@" + location.pathname : "");
      }
      function assign(self, f, v) {
        var r = fit(fields[f], v);
        if (!r[0] || self[f] === r[1]) { return; }
        if (hist && hist.of === f) { self._past.push(self[f]); if (self._past.length > hist.depth) { self._past.shift(); } self._future = []; }
        self[f] = r[1];
      }
      obj.init = function () {
        var self = this, el = this.$el;
        (def.seeded || []).forEach(function (n) {
          var a = el.getAttribute("data-plume-seed-" + n.replace(/_/g, "-"));
          if (a != null) { var r = seedValue(fields[n], a); if (r[0]) { self[n] = r[1]; } }
        });
        if (def.keep === "tab") {
          var saved = State.load(key());
          if (saved && saved.v === (def.version || "") && saved.s && typeof saved.s === "object") {
            names.forEach(function (n) { if (n in saved.s) { var r = fit(fields[n], saved.s[n]); if (r[0]) { self[n] = r[1]; } } });
          }
          var flush = function () {
            clearTimeout(self._timer); self._timer = 0;
            var s = {}; names.forEach(function (n) { s[n] = self[n]; });
            State.save(key(), { v: def.version || "", s: s });
          };
          self._save = flush;
          names.forEach(function (n) { self.$watch(n, function () { clearTimeout(self._timer); self._timer = setTimeout(flush, 120); }); });
          window.addEventListener("pagehide", flush);
        }
        el.setAttribute("data-plume-island-ready", "");
      };
      obj.destroy = function () { if (this._save) { this._save(); window.removeEventListener("pagehide", this._save); } };
      obj.reset = function () { var self = this; names.forEach(function (n) { self[n] = def.init[n]; }); self._past = []; self._future = []; };
      Object.defineProperty(obj, "can_undo", { enumerable: true, get: function () { return this._past.length > 0; } });
      Object.defineProperty(obj, "can_redo", { enumerable: true, get: function () { return this._future.length > 0; } });
      Object.keys(def.getters || {}).forEach(function (g) {
        var s = def.getters[g];
        Object.defineProperty(obj, g, { enumerable: true, get: s[0] === "not"
          ? function () { return !this[s[1]]; }
          : function () { var o = {}; o[s[1]] = s[3] ? !this[s[2]] : !!this[s[2]]; return o; } });
      });
      Object.keys(def.handlers || {}).forEach(function (h) {
        var x = def.handlers[h];
        obj[h] = function (e) {
          var self = this;
          if (x.do === "set") {
            if (x.fields) { Object.keys(x.fields).forEach(function (f) { assign(self, f, read(e, x.fields[f])); }); }
            else if ("from" in x) { assign(self, x.field, read(e, x.from)); }
            else { assign(self, x.field, x.to); }
          } else if (x.do === "toggle") { assign(self, x.field, !self[x.field]); }
          else if (x.do === "increment") { assign(self, x.field, self[x.field] + (x.by == null ? 1 : x.by)); }
          else if (x.do === "undo" && hist && self._past.length) { self._future.push(self[hist.of]); self[hist.of] = self._past.pop(); }
          else if (x.do === "redo" && hist && self._future.length) { self._past.push(self[hist.of]); self[hist.of] = self._future.pop(); }
          else if (x.do === "reset") { self.reset(); }
        };
      });
      return obj;
    };
  }
  var queue = [], started = false;
  function register(cname, f) {
    if (started && window.Alpine) {
      window.Alpine.data(cname, f);
      var roots = document.querySelectorAll('[x-data="' + cname + '"]');
      for (var i = 0; i < roots.length; i++) { if (!roots[i]._x_dataStack) { window.Alpine.initTree(roots[i]); } }
    } else { queue.push([cname, f]); }
  }
  document.addEventListener("alpine:init", function () {
    queue.forEach(function (q) { window.Alpine.data(q[0], q[1]); });
    queue = []; started = true;
  });
  if (window.Alpine && window.Alpine.version) {
    started = true;
    setTimeout(function () { var q = queue; queue = []; q.forEach(function (x) { register(x[0], x[1]); }); }, 0);
  }
  function offline() {
    if (window.Alpine) { return; }
    document.documentElement.classList.add("chirp-islands-offline");
    document.dispatchEvent(new CustomEvent("chirp-islands:offline"));
    if (window.console) { console.error("[chirp islands] Alpine did not load; islands show their server-rendered state only"); }
  }
  window.addEventListener("load", function () { setTimeout(offline, __OFFLINE_MS__); });
  window.ChirpState = State;
  window.ChirpIslands = {
    define: function (defs) { Object.keys(defs).forEach(function (n) { register("plume_" + n, component(n, defs[n])); }); },
    fit: fit
  };
})();
"""


class AlpineIslands:
    """Register declared islands and serve them as one same-origin script."""

    def __init__(
        self,
        islands: Iterable[IslandSpec] = (),
        *,
        path: str = "/_chirp/alpine-islands.js",
        persist_max_bytes: int = LIMITS["persist_max_bytes"],
        offline_after_ms: int = 4000,
    ) -> None:
        self.path = path
        self.persist_max_bytes = max(64, min(int(persist_max_bytes), LIMITS["persist_max_bytes"]))
        self.offline_after_ms = int(offline_after_ms)
        self._specs: dict[str, IslandSpec] = {}
        self._mounted_script: str | None = None
        for spec in islands:
            self.add(spec)

    def add(self, spec: IslandSpec) -> None:
        """Register one island. A bad declaration raises and nothing is registered."""
        if self._mounted_script is not None:
            raise IslandSpecError(
                "Register all island declarations before mounting AlpineIslands on the application."
            )
        problems = validate_spec(spec)
        if not problems and spec.name in self._specs:
            where = self._specs[spec.name].source
            problems.append(
                f"island {spec.name!r} is registered twice"
                + (f" (first in {where})" if where else "")
            )
        if len(self._specs) >= LIMITS["islands"]:
            problems.append(f"more than {LIMITS['islands']} islands in one app")
        if problems:
            raise IslandSpecError("; ".join(problems))
        self._specs[spec.name] = spec

    @property
    def islands(self) -> tuple[IslandSpec, ...]:
        return tuple(self._specs.values())

    def script(self) -> str:
        if self._mounted_script is not None:
            return self._mounted_script
        defs = {name: dict(spec.config) for name, spec in sorted(self._specs.items())}
        try:
            payload = json.dumps(
                defs, sort_keys=True, allow_nan=False, separators=(",", ":")
            ).replace("</", "<\\/")
        except (TypeError, ValueError) as exc:
            raise IslandSpecError(
                f"Island declarations must contain only valid JSON data. Check the supplied values ({exc})."
            ) from exc
        runtime = _RUNTIME.replace("__MAX_BYTES__", str(self.persist_max_bytes)).replace(
            "__OFFLINE_MS__", str(self.offline_after_ms)
        )
        return runtime + "window.ChirpIslands.define(" + payload + ");\n"

    def etag(self) -> str:
        return '"' + hashlib.sha256(self.script().encode()).hexdigest()[:16] + '"'

    def script_tag(self, nonce: str = "", prefix: str = "") -> str:
        nonce_attr = f' nonce="{html.escape(nonce, quote=True)}"' if nonce else ""
        src = html.escape(prefix.rstrip("/") + self.path, quote=True)
        version = self.etag().strip('"')
        # HTMLInject runs after Chirp emits Alpine. A second deferred tag would
        # run after Alpine scans x-data, too late to register the components.
        return f'<script src="{src}?v={version}" data-chirp="alpine-islands"{nonce_attr}></script>'

    # -- Chirp plugin protocol -------------------------------------------

    def register(self, app: Any, prefix: str) -> None:
        from chirp.http.request import Request
        from chirp.http.response import Response
        from chirp.middleware.inject import HTMLInject

        body = self.script()
        size = len(body.encode())
        if size > LIMITS["script_max_bytes"]:
            raise IslandSpecError(
                f"islands script is {size} bytes, the limit is {LIMITS['script_max_bytes']}."
            )
        self._mounted_script = body
        etag = self.etag()
        base = prefix.rstrip("/")

        async def serve(request: Request) -> Any:
            if request.headers.get("if-none-match") == etag:
                return Response("", status=304).with_header("ETag", etag)
            return (
                Response(body, content_type="text/javascript; charset=utf-8")
                .with_header("ETag", etag)
                .with_header("Cache-Control", "no-cache")
            )

        app.route(base + self.path, name="chirp.alpine_islands")(serve)
        if self._specs:
            app.add_middleware(
                HTMLInject(lambda nonce: self.script_tag(nonce, base), full_page_only=True)
            )
        app.register_contract_check(self._contract_check(app))

    def _contract_check(self, app: Any):
        def check(snapshot: Any, result: Any) -> None:
            from chirp.contracts.types import ContractIssue, Severity

            config = getattr(app, "config", None)
            if self._specs and config is not None and not getattr(config, "alpine", False):
                result.issues.append(
                    ContractIssue(
                        severity=Severity.ERROR,
                        category="alpine_islands",
                        message=f"{len(self._specs)} island(s) registered but Alpine is off",
                        details="set AppConfig(alpine=True); islands are inert without Alpine",
                    )
                )
            for spec in self._specs.values():
                for problem in validate_spec(spec):
                    result.issues.append(
                        ContractIssue(
                            severity=Severity.ERROR,
                            category="alpine_islands",
                            message=problem,
                            template=spec.source,
                        )
                    )

        return check
