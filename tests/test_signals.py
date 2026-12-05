"""Tests for the ``signal()`` primitive.

Covers the registry (register / emit / coalesce semantics), derived recompute on
dependency change, the auto-registered ``/_chirp/live`` EventStream emitting
named events, SSR initial seeding through the template globals, free-threading
concurrency (concurrent emits under the Lock — root AGENTS.md Lock proof), and
the dead-binding contract check (the #238 dead-ticker class).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading

import pytest

from chirp import App, Template
from chirp.config import AppConfig
from chirp.contracts.rules_signals import (
    check_signal_bindings,
    check_signal_mixed_audience_derived,
    check_signal_scope,
)
from chirp.contracts.types import Severity
from chirp.realtime.signal_globals import (
    apply_signal_connect,
    make_signal_globals,
    reset_referenced,
    reset_signal_audience,
    restore_referenced,
    set_signal_audience,
)
from chirp.realtime.signal_stream import make_signal_stream
from chirp.realtime.signals import (
    _SCOPE_PREFIX,
    DerivedSpec,
    SignalRegistry,
    SignalSpec,
    validate_signal_name,
)
from chirp.testing import TestClient

# ---------------------------------------------------------------------------
# Spec + name validation
# ---------------------------------------------------------------------------


class TestSignalName:
    def test_valid_names(self) -> None:
        for name in ("balance", "net_worth", "a.b", "ns:topic", "x-1"):
            assert validate_signal_name(name) == name

    def test_rejects_empty(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            validate_signal_name("")

    def test_rejects_illegal_chars(self) -> None:
        for bad in ("a b", "a/b", "a\nb", "a,b"):
            with pytest.raises(ValueError, match="invalid"):
                validate_signal_name(bad)


class TestSignalSpec:
    def test_render_defaults_to_str(self) -> None:
        spec = SignalSpec(name="x")
        assert spec.render_value(42) == "42"

    def test_render_uses_callable(self) -> None:
        spec = SignalSpec(name="x", render=lambda v: f"${v}")
        assert spec.render_value(5) == "$5"


# ---------------------------------------------------------------------------
# Registry: register / emit / cache
# ---------------------------------------------------------------------------


class TestRegistry:
    def test_register_and_introspect(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 100))
        assert reg.has("balance")
        assert reg.names == frozenset({"balance"})
        assert not reg.empty

    def test_empty_when_nothing_registered(self) -> None:
        assert SignalRegistry().empty

    def test_duplicate_registration_rejected(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="x"))
        with pytest.raises(ValueError, match="already registered"):
            reg.register(SignalSpec(name="x"))

    def test_initial_seeds_value_cache(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 1234, render=lambda v: f"{v:,}"))
        assert reg.current_rendered("balance") == "1,234"

    def test_emit_updates_cache(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 0))
        reg.emit("balance", 99)
        assert reg.cached_value("balance") == 99
        assert reg.current_rendered("balance") == "99"

    def test_emit_unregistered_raises(self) -> None:
        with pytest.raises(KeyError, match="not registered"):
            SignalRegistry().emit("ghost", 1)

    def test_render_for_emit_isolates_failure(self) -> None:
        reg = SignalRegistry()

        def boom(_v: object) -> str:
            raise RuntimeError("render kaput")

        reg.register(SignalSpec(name="x", render=boom))
        # Render failure returns None (event skipped) rather than propagating.
        assert reg.render_for_emit("x", 1) is None

    def test_coalesce_flag_recorded(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="log", coalesce=False))
        spec = reg.spec("log")
        assert spec is not None
        assert spec.coalesce is False

    def test_session_scoped_emit_isolates_cache_and_bus(self) -> None:
        """Session-scoped signals fan out on aud-scoped bus topics (#315)."""
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", audience="session", initial=lambda: 0))
        reg.emit("balance", 10, audience_key="alice")
        reg.emit("balance", 20, audience_key="bob")
        assert reg.cached_value("balance", audience_key="alice") == 10
        assert reg.cached_value("balance", audience_key="bob") == 20
        assert reg.cached_value("balance", audience_key="") is None

    def test_session_scoped_emit_requires_audience_key(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", audience="session"))
        with pytest.raises(ValueError, match="audience_key"):
            reg.emit("balance", 1)

    def test_session_names_property(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", audience="session"))
        reg.register(SignalSpec(name="ticker", audience="global"))
        reg.register(SignalSpec(name="notes", audience="session"))
        reg.register_derived(DerivedSpec(name="badge", deps=("notes",), compute=lambda n: len(n)))
        assert reg.session_names == frozenset({"balance", "notes", "badge"})

    def test_mixed_audience_derived_names_property(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="global_a", audience="global"))
        reg.register(SignalSpec(name="session_b", audience="session"))
        reg.register_derived(DerivedSpec(name="pure", deps=("global_a",), compute=lambda a: a))
        reg.register_derived(
            DerivedSpec(
                name="mixed",
                deps=("global_a", "session_b"),
                compute=lambda a, b: (a, b),
            )
        )
        assert reg.mixed_audience_derived_names == frozenset({"mixed"})


# ---------------------------------------------------------------------------
# Derived recompute on dependency change
# ---------------------------------------------------------------------------


class TestDerived:
    @pytest.mark.parametrize("operation", ["seed", "emit", "emit_local"])
    def test_join_reads_all_updated_inputs_once_per_session(self, operation) -> None:
        registry = SignalRegistry()
        registry.register(SignalSpec("base", audience="session"))
        registry.register_derived(DerivedSpec("twice", ("base",), lambda value: value * 2))
        seen = []

        def total(base, twice):
            seen.append((base, twice))
            return base + twice

        registry.register_derived(DerivedSpec("total", ("base", "twice"), total))
        update = getattr(registry, operation)
        update("base", 8, audience_key="other")
        for base in (1, 2, 3):
            update("base", base, audience_key="current")
            assert registry.current_rendered("total", audience_key="current") == str(3 * base)
            assert registry.cached_value("total", audience_key="other") == 24
        assert seen == [(8, 16), (1, 2), (2, 4), (3, 6)]
        assert registry.cached_rendered("total", audience_key="current") == (
            None if operation == "seed" else "9"
        )

    def test_unequal_branches_publish_only_changed_values(self) -> None:
        registry = SignalRegistry()
        registry.register(SignalSpec("base"))
        registry.register_derived(DerivedSpec("parity", ("base",), lambda n: n % 2))
        registry.register_derived(DerivedSpec("twice", ("base",), lambda n: n * 2))
        registry.register_derived(DerivedSpec("deep", ("twice",), lambda n: n + 10))
        registry.register_derived(DerivedSpec("join", ("deep", "parity"), lambda x, y: x - y))

        assert registry.current_rendered("join") is None
        registry.seed("base", 1)
        assert registry.current_rendered("join") == "11"
        assert registry.bus.emitted_count == 0
        registry.emit("base", 3)
        assert registry.cached_rendered("join") == "15"
        assert registry.bus.emitted_count == 4  # base, twice, deep, join
        registry.emit("base", 4)
        assert registry.cached_rendered("join") == "18"
        assert registry.bus.emitted_count == 9  # parity changed as well

    def test_failed_branch_does_not_feed_a_stale_value_to_a_join(self) -> None:
        registry = SignalRegistry()
        registry.register(SignalSpec("base"))

        def inverse(base):
            return 12 // base

        registry.register_derived(DerivedSpec("inverse", ("base",), inverse))
        registry.register_derived(DerivedSpec("joined", ("base", "inverse"), lambda x, y: x + y))
        registry.register_derived(DerivedSpec("sibling", ("base",), lambda x: x + 1))
        registry.emit("base", 3)
        registry.emit("base", 0)
        assert registry.cached_value("joined") == 7
        assert registry.cached_value("sibling") == 1
        registry.emit("base", 6)
        assert registry.cached_value("joined") == 8

    def test_first_emit_resolves_cold_inputs_from_an_independent_branch(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec("left", initial=lambda: 1))
        reg.register(SignalSpec("right", initial=lambda: 2))
        reg.register_derived(DerivedSpec("twice_right", ("right",), lambda n: 2 * n))
        reg.register_derived(DerivedSpec("join", ("left", "twice_right"), lambda a, b: a + b))
        assert reg.current_rendered("join") == "5"
        reg.emit("left", 2)
        assert reg.cached_rendered("join") == "6"
        assert reg.bus.emitted_count == 2

    def test_failed_input_stays_unavailable_until_its_own_audience_recovers(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec("left", audience="session"))
        reg.register(SignalSpec("right", audience="session"))
        reg.register_derived(DerivedSpec("inverse", ("left",), lambda n: 12 // n))
        reg.register_derived(DerivedSpec("join", ("inverse", "right"), lambda a, b: a + b))
        for session in ("a", "b"):
            reg.seed("right", 1, audience_key=session)
            reg.emit("left", 3, audience_key=session)
            assert reg.cached_rendered("join", audience_key=session) == "5"
        reg.emit("left", 0, audience_key="a")
        for session in ("a", "b"):
            reg.emit("right", 10, audience_key=session)
        assert reg.cached_rendered("join", audience_key="a") == "5"
        assert reg.cached_rendered("join", audience_key="b") == "14"
        reg.emit("left", 3, audience_key="a")  # inverse recovers to its prior value
        assert reg.cached_rendered("join", audience_key="a") == "14"

    async def test_page_renders_derived_join_on_first_paint_and_after_emit(self) -> None:
        from kida import DictLoader, Environment

        app = App(kida_env=Environment(loader=DictLoader({"page.html": "{{ signal('total') }}"})))

        @app.signal("base", initial=lambda: 1)
        async def base():
            yield 1

        @app.derived("twice", on=("base",))
        def twice(value):
            return 2 * value

        @app.derived("total", on=("base", "twice"))
        def total(value, twice):
            return value + twice

        @app.route("/")
        def page():
            return Template("page.html")

        async with TestClient(app) as client:
            assert ">3</span>" in (await client.get("/")).text
            app.emit("base", 2)
            assert ">6</span>" in (await client.get("/")).text
            app.emit("base", 3)
            assert ">9</span>" in (await client.get("/")).text

    def test_derived_recomputes_on_dependency_emit(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 10))
        reg.register(SignalSpec(name="holdings", initial=lambda: 5))
        reg.register_derived(
            DerivedSpec(name="net_worth", deps=("balance", "holdings"), compute=lambda b, h: b + h)
        )
        # SSR seed computes from cached deps.
        assert reg.current_rendered("net_worth") == "15"
        reg.emit("balance", 100)
        assert reg.cached_value("net_worth") == 105

    def test_derived_emits_on_any_dependency(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="a", initial=lambda: 1))
        reg.register(SignalSpec(name="b", initial=lambda: 2))
        reg.register_derived(DerivedSpec(name="sum", deps=("a", "b"), compute=lambda a, b: a + b))
        reg.emit("b", 40)
        assert reg.cached_value("sum") == 41

    def test_derived_compute_failure_isolated(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="a", initial=lambda: 0))

        def boom(_a: object) -> int:
            raise RuntimeError("compute kaput")

        reg.register_derived(DerivedSpec(name="bad", deps=("a",), compute=boom))
        # Emitting the dependency must not raise despite a failing derived.
        reg.emit("a", 1)
        assert reg.cached_value("a") == 1

    async def test_dependency_emit_publishes_derived_on_bus(self) -> None:
        """A dependency emit must FAN OUT the derived's topic on the bus too.

        Recomputing the value cache is not enough: the derived has its own
        ``sse-swap`` bindings, so a ``ChangeEvent`` MUST be published on the
        derived's scope or the badge never updates on the wire — the headline
        bug. This asserts the re-emit, not just the recompute.
        """
        reg = SignalRegistry()
        reg.register(SignalSpec(name="notifications", initial=lambda: ()))
        reg.register_derived(
            DerivedSpec(
                name="notif_badge", deps=("notifications",), compute=lambda notes: len(notes)
            )
        )

        received: list[object] = []

        async def watch() -> None:
            async for event in reg.bus.subscribe(_SCOPE_PREFIX + "notif_badge"):
                received.append(event)
                return

        task = asyncio.create_task(watch())
        await asyncio.sleep(0.02)  # let the subscriber register on the bus
        reg.emit("notifications", ("x", "y"))
        await asyncio.wait_for(task, timeout=1.0)

        assert len(received) == 1  # the derived re-emitted on its own scope
        assert reg.cached_value("notif_badge") == 2

    async def test_source_generator_path_recomputes_and_reemits_derived(self) -> None:
        """The source-generator path (registry.emit from a pumped source) must
        recompute + re-emit the derived exactly like an imperative app.emit.

        This is the reported regression: the notifications SOURCE yields, the
        merge stream pumps it through ``registry.emit``, and the derived badge
        must appear on the wire as its own named event.
        """

        async def source():
            await asyncio.sleep(0.02)
            yield ("a", "b", "c")
            await asyncio.sleep(1.0)  # keep the stream open past collection

        reg = SignalRegistry()
        reg.register(
            SignalSpec(
                name="notifications",
                initial=lambda: (),
                source=source,
                render=lambda notes: "|".join(notes),
            )
        )
        reg.register_derived(
            DerivedSpec(
                name="notif_badge",
                deps=("notifications",),
                compute=lambda notes: len(notes),
                render=lambda n: f"count={n}",
            )
        )
        stream = make_signal_stream(reg, ("notifications", "notif_badge"))
        gen = stream.generator.__aiter__()
        seen: dict[str, str] = {}
        try:
            for _ in range(2):
                event = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
                seen[event.name] = event.data
        finally:
            await gen.aclose()
        # BOTH the source signal AND its derived must surface on the wire.
        assert seen.get("notifications") == "a|b|c"
        assert seen.get("notif_badge") == "count=3"

    def test_transitive_derived_cascade(self) -> None:
        """A derived of a derived must recompute when the ROOT dependency emits.

        ``DerivedSpec`` docs promise recompute "whenever ANY of its deps
        changes" — and a derived's value changing IS a change. The cascade must
        be transitive, or a multi-stage derived chain silently stalls.
        """
        reg = SignalRegistry()
        reg.register(SignalSpec(name="a", initial=lambda: 1))
        reg.register_derived(DerivedSpec(name="b", deps=("a",), compute=lambda a: a + 1))
        reg.register_derived(DerivedSpec(name="c", deps=("b",), compute=lambda b: b * 10))
        reg.emit("a", 5)
        assert reg.cached_value("b") == 6
        assert reg.cached_value("c") == 60

    def test_pure_derived_reads_only_input_value(self) -> None:
        """The pure-derived contract: a derived computes from the emitted VALUE.

        A signal value carries everything its deriveds need (here a payload with
        both a list and its count), so the derived is a pure function of that
        value — deterministic regardless of any process-local store. This is the
        Lucky Cat ``notif_badge`` shape (``feed.unread``, never a store re-read),
        and the contract that makes deriveds correct across workers.
        """
        from dataclasses import dataclass

        @dataclass(frozen=True, slots=True)
        class Feed:
            notes: tuple[str, ...]
            unread: int

        reg = SignalRegistry()
        reg.register(SignalSpec(name="notifications", initial=lambda: Feed((), 0)))
        reg.register_derived(
            DerivedSpec(
                name="notif_badge",
                deps=("notifications",),
                compute=lambda feed: feed.unread,  # PURE: reads only the input value
            )
        )
        reg.emit("notifications", Feed(("a", "b", "c"), 3))
        assert reg.cached_value("notif_badge") == 3
        # A later snapshot with the watermark advanced clears the badge purely.
        reg.emit("notifications", Feed(("a", "b", "c"), 0))
        assert reg.cached_value("notif_badge") == 0


# ---------------------------------------------------------------------------
# Emit dedup (#3): an unchanged value is idempotent — skip the redundant event
# ---------------------------------------------------------------------------


class TestEmitDedup:
    """A pure render maps equal values to equal payloads, so re-emitting an
    unchanged value would fan out a byte-identical swap. The registry skips it
    (and the derived cascade) unless the signal opts out with ``coalesce=False``."""

    async def _events_on(self, reg, scope, emits, *, gap=0.03):
        """Subscribe to *scope*, run each thunk in *emits* with a gap between (so the
        bus delivers each event before the next, isolating registry dedup from any
        bus-level coalescing), and return the events received on that scope."""
        received: list[object] = []

        async def watch() -> None:
            async for event in reg.bus.subscribe(scope):
                received.append(event)  # noqa: PERF401 - background collector, cancelled (no comprehension)

        task = asyncio.create_task(watch())
        await asyncio.sleep(0.02)
        for thunk in emits:
            thunk()
            await asyncio.sleep(gap)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return received

    async def test_repeat_value_is_deduped(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance"))
        events = await self._events_on(
            reg,
            _SCOPE_PREFIX + "balance",
            [lambda: reg.emit("balance", 5), lambda: reg.emit("balance", 5)],
        )
        assert len(events) == 1  # the identical second emit is skipped

    async def test_changed_value_emits_each_time(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance"))
        events = await self._events_on(
            reg,
            _SCOPE_PREFIX + "balance",
            [lambda: reg.emit("balance", 5), lambda: reg.emit("balance", 6)],
        )
        assert len(events) == 2

    async def test_coalesce_false_emits_repeats(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="log", coalesce=False))  # append/drop-sensitive
        events = await self._events_on(
            reg,
            _SCOPE_PREFIX + "log",
            [lambda: reg.emit("log", "x"), lambda: reg.emit("log", "x")],
        )
        assert len(events) == 2  # every emit fires, even a repeat value

    async def test_derived_unchanged_projection_is_deduped(self) -> None:
        # The source value CHANGES but the derived projection is identical → the
        # derived emits once (rank/project once, emit only on a real change).
        reg = SignalRegistry()
        reg.register(SignalSpec(name="src"))
        reg.register_derived(DerivedSpec(name="parity", deps=("src",), compute=lambda n: n % 2))
        events = await self._events_on(
            reg,
            _SCOPE_PREFIX + "parity",
            [lambda: reg.emit("src", 2), lambda: reg.emit("src", 4)],  # both even → parity 0
        )
        assert len(events) == 1


# ---------------------------------------------------------------------------
# Free-threading: concurrent emits under the Lock (AGENTS.md Lock proof)
# ---------------------------------------------------------------------------


class TestConcurrency:
    def test_concurrent_emits_are_lock_safe(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="counter", initial=lambda: 0))
        reg.register_derived(DerivedSpec(name="double", deps=("counter",), compute=lambda c: c * 2))

        n_threads = 16
        per_thread = 200
        barrier = threading.Barrier(n_threads)

        def worker(base: int) -> None:
            barrier.wait()
            for i in range(per_thread):
                reg.emit("counter", base * per_thread + i)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # The cache must hold a coherent (not torn) value, and the derived must
        # be a consistent double of *some* committed counter value — no crash,
        # no partial state, under contended Lock access.
        counter = reg.cached_value("counter")
        double = reg.cached_value("double")
        assert isinstance(counter, int)
        assert isinstance(double, int)
        # double is always exactly 2x a value that was committed at some point.
        assert double % 2 == 0


# ---------------------------------------------------------------------------
# Template globals: SSR seeding + connect wrapper
# ---------------------------------------------------------------------------


class TestGlobals:
    def test_signal_global_seeds_initial(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 1234, render=lambda v: f"{v:,}"))
        globals_ = make_signal_globals(reg)
        html = str(globals_["signal"]("balance"))
        assert 'sse-swap="balance"' in html
        assert 'hx-target="this"' in html
        assert "1,234" in html  # seeded, no flash

    @pytest.mark.issue(544)
    def test_htmx4_globals_emit_native_connection_and_stable_markers(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 1234))
        globals_ = make_signal_globals(reg, htmx4=True)
        token = reset_referenced()
        try:
            connect = str(globals_["signal_connect"]())
            scalar = str(globals_["signal"]("balance"))
            block = str(globals_["signal_block"]("balance"))
            attrs = str(globals_["signal_bind"]("balance"))
            html = apply_signal_connect(connect)
        finally:
            restore_referenced(token)

        assert html == '<div hx-sse:connect="/_chirp/live?topics=balance">'
        assert scalar == '<span data-chirp-signal="balance">1234</span>'
        assert block == '<div data-chirp-signal="balance">1234</div>'
        assert attrs == 'data-chirp-signal="balance"'
        assert "sse-swap" not in scalar + block + attrs

    def test_signal_global_no_seed_when_unset(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="ticker"))  # no initial
        globals_ = make_signal_globals(reg)
        html = str(globals_["signal"]("ticker"))
        assert 'sse-swap="ticker"' in html
        assert html.endswith("></span>")  # empty inner

    def test_signal_block_global_emits_div(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="card", initial=lambda: "<b>hi</b>"))
        globals_ = make_signal_globals(reg)
        html = str(globals_["signal_block"]("card"))
        assert html.startswith('<div sse-swap="card"')
        assert "<b>hi</b>" in html  # HTML fragment seed not escaped

    def test_signal_connect_scopes_to_referenced_topics(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="a", initial=lambda: 1))
        reg.register(SignalSpec(name="b", initial=lambda: 2))
        globals_ = make_signal_globals(reg)
        token = reset_referenced()
        try:
            # Layout ordering: connect often renders before body bindings record.
            connect = str(globals_["signal_connect"]())
            str(globals_["signal"]("a"))
            html = apply_signal_connect(connect)
            assert 'hx-ext="sse"' in html
            assert 'sse-connect="/_chirp/live?topics=a"' in html
            assert "topics=b" not in html
        finally:
            restore_referenced(token)

    def test_signal_connect_subscribes_all_when_no_topics(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="a", initial=lambda: 1))
        globals_ = make_signal_globals(reg)
        token = reset_referenced()
        try:
            connect = str(globals_["signal_connect"]())
            html = apply_signal_connect(connect)
            assert 'sse-connect="/_chirp/live"' in html
            assert "topics=" not in html
        finally:
            restore_referenced(token)

    @pytest.mark.issue(544)
    async def test_concurrent_htmx4_finalization_does_not_leak_topics_or_audiences(
        self,
    ) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="alpha"))
        reg.register(SignalSpec(name="beta"))
        globals_ = make_signal_globals(reg, htmx4=True)

        async def render(name: str, audience: str) -> str:
            referenced_token = reset_referenced()
            audience_token = set_signal_audience(audience)
            try:
                connect = str(globals_["signal_connect"]())
                await asyncio.sleep(0)
                str(globals_["signal"](name))
                await asyncio.sleep(0)
                return apply_signal_connect(connect)
            finally:
                reset_signal_audience(audience_token)
                restore_referenced(referenced_token)

        alpha, beta = await asyncio.gather(
            render("alpha", "visitor-a"),
            render("beta", "visitor-b"),
        )
        assert alpha == '<div hx-sse:connect="/_chirp/live?topics=alpha">'
        assert beta == '<div hx-sse:connect="/_chirp/live?topics=beta">'
        assert "visitor-a" not in alpha
        assert "visitor-b" not in beta

    @pytest.mark.issue(544)
    async def test_htmx4_page_has_no_js_ssr_seed_and_one_scoped_connection(
        self,
        tmp_path,
    ) -> None:
        template = tmp_path / "page.html"
        template.write_text(
            "{{ signal_connect() }}"
            "{{ signal('balance') }}"
            "<strong {{ signal_bind('balance') }}>seed</strong>"
            "{{ signal_block('alerts') }}"
            "</div>"
        )
        from chirp.app.htmx_manifest import HTMX4_PREVIEW_VERSION

        app = App(
            AppConfig(
                template_dir=tmp_path,
                htmx=True,
                htmx_version=HTMX4_PREVIEW_VERSION,
            )
        )

        @app.signal("balance", initial=lambda: 7)
        async def balance():
            if False:
                yield 0

        @app.signal("alerts", initial=lambda: "<b>ready</b>")
        async def alerts():
            if False:
                yield ""

        @app.route("/")
        def index():
            return Template("page.html")

        async with TestClient(app) as client:
            response = await client.get("/")

        assert response.status == 200
        assert response.text.count("hx-sse:connect=") == 1
        assert "topics=alerts,balance" in response.text
        assert response.text.count('data-chirp-signal="balance"') == 2
        assert '<span data-chirp-signal="balance">7</span>' in response.text
        assert '<div data-chirp-signal="alerts"><b>ready</b></div>' in response.text

    def test_signal_attrs_emits_bare_attrs_no_wrapper(self) -> None:
        """signal_attrs binds an EXISTING element: it emits only the attributes
        (sse-swap + hx-target), no <span>/<div> wrapper, so a layout's own grid
        container becomes a live sink without breaking its layout."""
        reg = SignalRegistry()
        reg.register(SignalSpec(name="board", initial=lambda: "x"))
        globals_ = make_signal_globals(reg)
        attrs = str(globals_["signal_attrs"]("board"))
        assert attrs == 'sse-swap="board" hx-target="this"'
        # No element is emitted (it decorates an existing tag).
        assert "<" not in attrs
        assert ">" not in attrs

    def test_signal_attrs_is_contract_detected(self) -> None:
        """A signal_attrs('x') call is recognised by the dead-binding contract by
        its call-site (like signal()/signal_block()), so the binding is validated
        even though the element's sse-swap is produced at render time."""
        # Bound + registered → no issue; bound + unregistered → dead-binding ERROR.
        ok = check_signal_bindings(
            {"page.html": "{{ signal_connect() }}<section {{ signal_attrs('board') }}>"},
            frozenset({"board"}),
        )
        assert not [i for i in ok if i.severity is Severity.ERROR]
        dead = check_signal_bindings(
            {"page.html": "{{ signal_connect() }}<section {{ signal_attrs('typo') }}>"},
            frozenset({"board"}),
        )
        assert any(i.category == "signal_dead_binding" for i in dead)


# ---------------------------------------------------------------------------
# /_chirp/live route: EventStream emitting named events
# ---------------------------------------------------------------------------


class TestLiveStream:
    @pytest.mark.issue(699)
    async def test_live_route_rejects_forged_audience_and_unknown_topics(self) -> None:
        app = App(config=AppConfig())

        @app.signal("balance")
        async def balance():
            if False:
                yield 0

        async with TestClient(app) as client:
            forged = await client.get("/_chirp/live?topics=balance&aud=visitor-a")
            unknown = await client.get("/_chirp/live?topics=ghost")
            empty = await client.get("/_chirp/live?topics=")
        assert forged.status == 400
        assert unknown.status == 400
        assert empty.status == 400
        assert "visitor-a" not in forged.text

    @pytest.mark.issue(699)
    async def test_live_route_authorizes_session_topics_from_server_state(self) -> None:
        from chirp.middleware.session_signals import (
            SessionSignalConfig,
            SessionSignalMiddleware,
        )

        app = App(config=AppConfig())

        @app.signal("balance", audience="session")
        async def balance():
            yield 42
            await asyncio.sleep(1)

        app.add_middleware(
            SessionSignalMiddleware(
                SessionSignalConfig(
                    app=app,
                    audience_key=lambda: "visitor-a",
                    seeds={},
                    require_authenticated=False,
                )
            )
        )
        async with TestClient(app) as client:
            result = await client.sse("/_chirp/live?topics=balance", max_events=1)
        assert result.status == 200
        assert [(event.event, event.data) for event in result.events] == [("balance", "42")]

    @pytest.mark.issue(699)
    async def test_live_route_rejects_unauthorized_session_topic(self) -> None:
        app = App(config=AppConfig())

        @app.signal("balance", audience="session")
        async def balance():
            if False:
                yield 0

        async with TestClient(app) as client:
            response = await client.get("/_chirp/live?topics=balance")
        assert response.status == 403

    async def test_stream_emits_named_event_on_emit(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", initial=lambda: 0))
        stream = make_signal_stream(reg, ("balance",))
        gen = stream.generator.__aiter__()

        # Give the subscriber task a tick to register, then emit.
        async def _emit_later() -> None:
            await asyncio.sleep(0.02)
            reg.emit("balance", 777)

        task = asyncio.create_task(_emit_later())
        event = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        await task
        assert event.name == "balance"
        assert event.data == "777"
        await gen.aclose()

    async def test_stream_from_async_source(self) -> None:
        reg = SignalRegistry()

        async def source():
            yield 1
            yield 2
            await asyncio.sleep(1.0)  # keep stream open past collection

        reg.register(SignalSpec(name="ticks", source=source))
        stream = make_signal_stream(reg, ("ticks",))
        gen = stream.generator.__aiter__()
        first = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        assert first.name == "ticks"
        assert first.data in {"1", "2"}
        await gen.aclose()

    @pytest.mark.issue(544)
    async def test_session_streams_receive_only_their_audience(self) -> None:
        reg = SignalRegistry()
        reg.register(SignalSpec(name="balance", audience="session"))
        alice = make_signal_stream(reg, ("balance",), audience_key="alice").generator.__aiter__()
        bob = make_signal_stream(reg, ("balance",), audience_key="bob").generator.__aiter__()
        alice_next = asyncio.create_task(alice.__anext__())
        bob_next = asyncio.create_task(bob.__anext__())
        await asyncio.sleep(0.02)
        reg.emit("balance", 10, audience_key="alice")
        reg.emit("balance", 20, audience_key="bob")
        try:
            alice_event, bob_event = await asyncio.gather(alice_next, bob_next)
            assert (alice_event.name, alice_event.data) == ("balance", "10")
            assert (bob_event.name, bob_event.data) == ("balance", "20")
        finally:
            await alice.aclose()
            await bob.aclose()

    @pytest.mark.issue(317)
    async def test_stream_skips_unbound_async_sources(self) -> None:
        """Topic-scoped connections pump only the requested primary sources (#317)."""
        reg = SignalRegistry()
        pumped: set[str] = set()

        async def balance_source():
            pumped.add("balance")
            yield 1
            await asyncio.sleep(1.0)

        async def ticker_source():
            pumped.add("ticker")
            yield 2
            await asyncio.sleep(1.0)

        reg.register(SignalSpec(name="balance", source=balance_source))
        reg.register(SignalSpec(name="ticker", source=ticker_source))
        stream = make_signal_stream(reg, ("balance",))
        gen = stream.generator.__aiter__()
        event = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        await gen.aclose()
        assert event.name == "balance"
        assert pumped == {"balance"}

    @pytest.mark.issue(355)
    async def test_source_recovers_after_transient_failure(self) -> None:
        """A transient source error must not permanently kill the signal: the pump
        restarts (bounded backoff) and resumes emitting on the same connection."""
        reg = SignalRegistry()
        calls = {"n": 0}

        async def source():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient boom")
            yield "ok"
            await asyncio.sleep(1.0)  # hold the stream open past collection

        reg.register(SignalSpec(name="ticks", source=source))
        stream = make_signal_stream(reg, ("ticks",))
        gen = stream.generator.__aiter__()
        # First source() raised; the pump re-invokes source() and the retry yields.
        event = await asyncio.wait_for(gen.__anext__(), timeout=3.0)
        assert event.name == "ticks"
        assert event.data == "ok"
        assert calls["n"] >= 2, "source was not re-invoked after the transient failure"
        await gen.aclose()

    @pytest.mark.issue(355)
    async def test_source_gives_up_after_repeated_failures(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A source that raises on every restart is abandoned after a bounded
        number of attempts (no infinite hot-loop) and logs a final give-up error."""
        from chirp.realtime import signal_stream as ss

        monkeypatch.setattr(ss, "_SOURCE_RESTART_BACKOFF_S", 0.0)
        monkeypatch.setattr(ss, "_MAX_SOURCE_RESTARTS", 3)
        reg = SignalRegistry()
        calls = {"n": 0}

        async def source():
            calls["n"] += 1
            if False:  # pragma: no cover - marks this an async generator
                yield
            raise RuntimeError("always boom")

        reg.register(SignalSpec(name="ticks", source=source))
        stream = make_signal_stream(reg, ("ticks",))
        gen = stream.generator.__aiter__()
        # No event ever arrives; the pump must give up rather than spin forever.
        with (
            caplog.at_level(logging.WARNING, logger="chirp.signals"),
            pytest.raises((TimeoutError, asyncio.TimeoutError)),
        ):
            await asyncio.wait_for(gen.__anext__(), timeout=0.5)
        with contextlib.suppress(Exception):
            await gen.aclose()
        assert calls["n"] == 3, "pump did not stop at _MAX_SOURCE_RESTARTS attempts"
        assert any("giving up" in r.getMessage() for r in caplog.records), caplog.text

    async def test_app_autoregisters_live_route(self) -> None:
        app = App(config=AppConfig())

        @app.signal("balance", initial=lambda: 5)
        async def balance():  # pragma: no cover - source not pumped in this test
            if False:
                yield 0

        app.freeze()
        paths = {r.path for r in app._runtime_state.router.routes}
        assert "/_chirp/live" in paths

    async def test_no_live_route_without_signals(self) -> None:
        app = App(config=AppConfig())

        @app.route("/")
        def home():
            from chirp.templating.returns import InlineTemplate

            return InlineTemplate("<p>hi</p>")

        app.freeze()
        paths = {r.path for r in app._runtime_state.router.routes}
        assert "/_chirp/live" not in paths

    async def test_live_route_end_to_end(self) -> None:
        app = App(config=AppConfig())

        @app.signal("balance", initial=lambda: 0)
        async def balance():
            for amount in (10, 20, 30):
                yield amount
            await asyncio.sleep(1.0)

        app.freeze()
        async with TestClient(app) as client:
            result = await client.sse("/_chirp/live?topics=balance", max_events=3)
        assert result.status == 200
        assert result.headers.get("content-type") == "text/event-stream"
        events = [e for e in result.events if e.event == "balance"]
        assert events, f"no balance events in {result.events!r}"
        assert {e.data for e in events} <= {"10", "20", "30"}

    @pytest.mark.issue(544)
    async def test_htmx4_live_route_targets_all_signal_sinks_and_keeps_falsy_values(
        self,
    ) -> None:
        from chirp.app.htmx_manifest import HTMX4_PREVIEW_VERSION

        app = App(config=AppConfig(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION))

        @app.signal("status", initial=lambda: "seed")
        async def status():
            for value in (0, "", []):
                yield value
                await asyncio.sleep(0.03)

        app.freeze()
        async with TestClient(app) as client:
            result = await client.sse(
                "/_chirp/live?topics=status",
                request_type="partial",
                max_events=3,
            )

        assert result.headers["vary"] == "Accept, HX-Request-Type"
        assert [event.event for event in result.events] == [None, None, None]
        assert [event.data for event in result.events] == [
            "<hx-partial hx-target='[data-chirp-signal=\"status\"]'>0</hx-partial>",
            "<hx-partial hx-target='[data-chirp-signal=\"status\"]'></hx-partial>",
            "<hx-partial hx-target='[data-chirp-signal=\"status\"]'>[]</hx-partial>",
        ]


# ---------------------------------------------------------------------------
# App method wiring
# ---------------------------------------------------------------------------


class TestAppWiring:
    def test_emit_before_registration_raises(self) -> None:
        app = App(config=AppConfig())
        with pytest.raises(KeyError, match="not registered"):
            app.emit("ghost", 1)

    def test_imperative_emit_updates_cache(self) -> None:
        app = App(config=AppConfig())

        @app.signal("balance", initial=lambda: 0)
        async def balance():  # pragma: no cover
            if False:
                yield 0

        app.emit("balance", 42)
        assert app._mutable_state.signal_registry.cached_value("balance") == 42

    def test_derived_method_registers(self) -> None:
        app = App(config=AppConfig())

        @app.signal("a", initial=lambda: 1)
        async def a():  # pragma: no cover
            if False:
                yield 0

        @app.derived("doubled", on=("a",))
        def doubled(a_val):
            return a_val * 2

        reg = app._mutable_state.signal_registry
        assert "doubled" in reg.names
        reg.emit("a", 5)
        assert reg.cached_value("doubled") == 10

    def test_signal_globals_registered_at_freeze(self) -> None:
        app = App(config=AppConfig())

        @app.signal("x", initial=lambda: 1)
        async def x():  # pragma: no cover
            if False:
                yield 0

        app.freeze()
        for name in ("signal", "signal_block", "signal_connect"):
            assert name in app._mutable_state.template_globals


# ---------------------------------------------------------------------------
# Contract check: dead binding (#238 dead-ticker class)
# ---------------------------------------------------------------------------


class TestDeadBindingCheck:
    def test_dead_binding_is_error_issue_238(self) -> None:
        """A signal binding with no producer is an ERROR (#238 dead-ticker class)."""
        sources = {
            "page.html": (
                '<div hx-ext="sse" sse-connect="/_chirp/live" hx-disinherit="hx-target hx-swap">'
                '<span sse-swap="balance" hx-target="this">0</span>'
                "</div>"
            )
        }
        issues = check_signal_bindings(sources, frozenset())  # no producers
        # No registry => SSE crossref owns the case; this rule stays silent.
        assert issues == []

        # With other signals registered but not 'balance', it's a dead binding.
        issues = check_signal_bindings(sources, frozenset({"ticker"}))
        dead = [i for i in issues if i.category == "signal_dead_binding"]
        assert len(dead) == 1
        assert dead[0].severity is Severity.ERROR
        assert "balance" in dead[0].message

    def test_registered_binding_passes(self) -> None:
        sources = {
            "page.html": (
                '<div hx-ext="sse" sse-connect="/_chirp/live">'
                '<span sse-swap="balance" hx-target="this">0</span>'
                "</div>"
            )
        }
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        assert not [i for i in issues if i.category == "signal_dead_binding"]

    @pytest.mark.issue(544)
    def test_htmx4_marker_dead_binding_is_error(self) -> None:
        sources = {
            "page.html": (
                '<div hx-sse:connect="/_chirp/live"><span data-chirp-signal="typo">0</span></div>'
            )
        }
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        dead = [issue for issue in issues if issue.category == "signal_dead_binding"]
        assert len(dead) == 1
        assert dead[0].severity is Severity.ERROR
        assert "typo" in dead[0].message

    @pytest.mark.issue(544)
    def test_composed_htmx4_raw_marker_gets_topic_scoping_nudge(self) -> None:
        sources = {
            "_layout.html": "{{ signal_connect() }}",
            "page.html": '<span data-chirp-signal="balance">0</span>',
        }
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        nudges = [issue for issue in issues if issue.category == "signal_raw_marker"]
        assert len(nudges) == 1
        assert "signal_bind" in nudges[0].message

    def test_signal_connect_global_recognized(self) -> None:
        sources = {
            "page.html": (
                '{{ signal_connect() }}<span sse-swap="balance" hx-target="this">0</span></div>'
            )
        }
        issues = check_signal_bindings(sources, frozenset({"other"}))
        dead = [i for i in issues if i.category == "signal_dead_binding"]
        assert len(dead) == 1
        assert "balance" in dead[0].message

    def test_orphan_producer_is_info(self) -> None:
        sources = {"page.html": "<p>no bindings here</p>"}
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        orphans = [i for i in issues if i.category == "signal_orphan"]
        assert len(orphans) == 1
        assert orphans[0].severity is Severity.INFO

    @pytest.mark.issue(316)
    def test_composed_page_raw_sse_swap_dead_binding(self) -> None:
        """Hand-written sse-swap on a page under signal_connect() is validated (#316)."""
        sources = {
            "_layout.html": "{{ signal_connect() }}<div>{% block content %}{% endblock %}</div>",
            "page.html": '<span sse-swap="typo" hx-target="this">0</span>',
        }
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        dead = [i for i in issues if i.category == "signal_dead_binding"]
        assert len(dead) == 1
        assert "typo" in dead[0].message

    def test_composed_page_raw_sse_swap_nudge(self) -> None:
        sources = {
            "_layout.html": "{{ signal_connect() }}",
            "page.html": '<span sse-swap="balance" hx-target="this">0</span>',
        }
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        nudges = [i for i in issues if i.category == "signal_raw_sse_swap"]
        assert len(nudges) == 1
        assert "signal_bind" in nudges[0].message

    @pytest.mark.issue(316)
    def test_competing_sse_scope_not_signal_binding(self) -> None:
        """A page with its own sse_scope stream must not false-positive (#316)."""
        sources = {
            "_layout.html": "{{ signal_connect() }}",
            "detail.html": (
                '{% from "chirp/sse.html" import sse_scope %}{{ sse_scope("/markets/BTC/stream") }}'
            ),
        }
        issues = check_signal_bindings(sources, frozenset({"balance"}))
        assert not [i for i in issues if i.category == "signal_dead_binding"]
        assert not [i for i in issues if i.category == "signal_raw_sse_swap"]


class TestSignalScopeCheck:
    def test_session_scoped_signal_without_session_middleware_is_error(self) -> None:
        issues = check_signal_scope([], frozenset({"balance"}))
        assert len(issues) == 1
        assert issues[0].category == "signal_scope"
        assert issues[0].severity is Severity.ERROR
        assert "balance" in issues[0].message
        assert "SessionMiddleware" in issues[0].message

    def test_session_scoped_signal_with_session_middleware_passes(self) -> None:
        from chirp.middleware.session_signals import (
            SessionSignalConfig,
            SessionSignalMiddleware,
        )
        from chirp.middleware.sessions import SessionConfig, SessionMiddleware

        mw = SessionMiddleware(SessionConfig(secret_key="test"))
        signal_mw = SessionSignalMiddleware(
            SessionSignalConfig(app=object(), audience_key=lambda: "visitor", seeds={})
        )
        issues = check_signal_scope([mw, signal_mw], frozenset({"balance", "notifications"}))
        assert issues == []

    @pytest.mark.issue(699)
    def test_session_scoped_signal_requires_server_audience_middleware(self) -> None:
        from chirp.middleware.sessions import SessionConfig, SessionMiddleware

        mw = SessionMiddleware(SessionConfig(secret_key="test"))
        issues = check_signal_scope([mw], frozenset({"balance"}))
        assert len(issues) == 1
        assert "SessionSignalMiddleware" in issues[0].message

    def test_no_session_signals_skips_check(self) -> None:
        issues = check_signal_scope([], frozenset())
        assert issues == []

    def test_mixed_audience_derived_warns(self) -> None:
        issues = check_signal_mixed_audience_derived(frozenset({"net_worth"}))
        assert len(issues) == 1
        assert issues[0].severity is Severity.WARNING
        assert issues[0].category == "signal_scope"
        assert "net_worth" in issues[0].message

    def test_app_check_catches_missing_session_middleware(self) -> None:
        from chirp.contracts import check_hypermedia_surface
        from chirp.middleware.session_signals import (
            SessionSignalConfig,
            SessionSignalMiddleware,
        )
        from chirp.middleware.sessions import SessionConfig, SessionMiddleware

        app = App(config=AppConfig())

        @app.signal("balance", audience="session", initial=lambda: 0)
        async def balance():  # pragma: no cover
            if False:
                yield 0

        app.add_middleware(SessionMiddleware(SessionConfig(secret_key="test")))
        app.add_middleware(
            SessionSignalMiddleware(
                SessionSignalConfig(app=app, audience_key=lambda: "visitor", seeds={})
            )
        )
        app.freeze()
        assert not [
            i
            for i in check_hypermedia_surface(app).issues
            if i.category == "signal_scope" and i.severity is Severity.ERROR
        ]

        bare = App(config=AppConfig())

        @bare.signal("balance", audience="session", initial=lambda: 0)
        async def balance_bare():  # pragma: no cover
            if False:
                yield 0

        bare.freeze()
        scope_errors = [
            i
            for i in check_hypermedia_surface(bare).issues
            if i.category == "signal_scope" and i.severity is Severity.ERROR
        ]
        assert len(scope_errors) == 1
        assert "balance" in scope_errors[0].message
