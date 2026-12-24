"""Rendering tests for chirp/status.html."""

from __future__ import annotations

from pathlib import Path

import pytest
from kida import Environment, PackageLoader

pytestmark = pytest.mark.issue(1106)

_MACRO = '{% from "chirp/status.html" import stream_status, pending_region %}'
_SOURCE = (
    Path(__file__).resolve().parents[1] / "src/chirp/templating/macros/chirp/status.html"
).read_text(encoding="utf-8")


def _render(source: str, *, tier: str = "2-managed", **ctx: object) -> str:
    env = Environment(
        loader=PackageLoader("chirp.templating", "macros"),
        autoescape=True,
        strict_undefined=True,
    )
    env.add_global("__chirp_htmx_tier__", tier)
    return env.from_string(source).render(ctx).strip()


def _status(
    phase: str, detail: str | None = None, elapsed_ms: int | None = None
) -> dict[str, object]:
    return {"phase": phase, "detail": detail, "elapsed_ms": elapsed_ms}


class TestStreamStatus:
    @pytest.mark.parametrize("tier", ["2-managed", "4-preview"])
    @pytest.mark.parametrize(
        ("phase", "detail", "text", "attr"),
        [
            ("queued", None, "Queued", 'aria-live="polite"'),
            ("loading", None, "Loading", 'aria-live="polite"'),
            ("loading", "llama3.2", "Loading llama3.2", 'aria-live="polite"'),
            ("thinking", "secret-reasoning", "Thinking secret-reasoning", 'aria-live="polite"'),
            ("streaming", None, "Responding", 'aria-live="polite"'),
            ("done", None, "", 'aria-live="polite"'),
            ("error", "provider blew up", "provider blew up", 'role="alert"'),
            ("cancelled", None, "Cancelled", 'role="status"'),
        ],
    )
    def test_phase_text_and_live_region(
        self,
        tier: str,
        phase: str,
        detail: str | None,
        text: str,
        attr: str,
    ) -> None:
        html = _render(
            _MACRO + "{{ stream_status(status) }}",
            tier=tier,
            status=_status(phase, detail),
        )
        other = _render(
            _MACRO + "{{ stream_status(status) }}",
            tier="4-preview" if tier == "2-managed" else "2-managed",
            status=_status(phase, detail),
        )
        assert html == other
        assert f'data-chirp-phase="{phase}"' in html
        assert attr in html
        if phase == "error":
            assert "aria-live" not in html
        if phase == "cancelled":
            assert "aria-live" not in html
        if text:
            assert text in html
        else:
            assert "Queued" not in html
            assert "Loading" not in html
            assert "Thinking" not in html
            assert "Responding" not in html
            assert "Cancelled" not in html
        assert "hx-sse" not in html
        assert "sse-connect" not in html

    def test_retry_button_requires_both_action_and_target(self) -> None:
        both = _render(
            _MACRO + '{{ stream_status(status, retry_action="/ask", retry_target="#answer") }}',
            status=_status("error", "stalled"),
        )
        assert 'hx-post="/ask"' in both
        assert 'hx-target="#answer"' in both
        assert ">Retry<" in both

        action_only = _render(
            _MACRO + '{{ stream_status(status, retry_action="/ask") }}',
            status=_status("error", "stalled"),
        )
        target_only = _render(
            _MACRO + '{{ stream_status(status, retry_target="#answer") }}',
            status=_status("error", "stalled"),
        )
        assert "Retry" not in action_only
        assert "Retry" not in target_only

    def test_cancel_url_is_a_link(self) -> None:
        html = _render(
            _MACRO + '{{ stream_status(status, cancel_url="/runs/1/cancel") }}',
            status=_status("streaming"),
        )
        assert '<a href="/runs/1/cancel">Cancel</a>' in html

    def test_error_detail_is_escaped(self) -> None:
        html = _render(
            _MACRO + "{{ stream_status(status) }}",
            status=_status("error", "<script>alert(1)</script>"),
        )
        assert "<script>alert" not in html
        assert "&lt;script&gt;" in html

    def test_macro_has_no_htmx_tier_branch(self) -> None:
        assert "__chirp_htmx_tier__" not in _SOURCE
        assert "hx-sse" not in _SOURCE
        assert "sse-connect" not in _SOURCE
        assert "issue #939" in _SOURCE


class TestPendingRegion:
    @pytest.mark.parametrize("tier", ["2-managed", "4-preview"])
    def test_default_and_custom_label(self, tier: str) -> None:
        default = _render(_MACRO + "{{ pending_region() }}", tier=tier)
        custom = _render(
            _MACRO + '{{ pending_region("Building the report") }}',
            tier=tier,
        )
        assert 'aria-live="polite"' in default
        assert "htmx-indicator" in default
        assert 'style="opacity:1;visibility:visible"' in default
        assert ">Working<" in default
        assert ">Building the report<" in custom
        assert "hx-sse" not in custom
        assert default == _render(
            _MACRO + "{{ pending_region() }}",
            tier="4-preview" if tier == "2-managed" else "2-managed",
        )
