"""UI-neutral hypermedia handoff helpers Chirp owns.

Covers the minimal browser-facing contract for shell and fragment responses:

- focus target / fallback after swaps
- document title and history (HX-Push-Url / HX-Replace-Url)
- announcements via a live region OOB payload
- OOB transport helpers that compose with existing shell regions

The CSP-safe handoff runtime delivers focus after the swap. Htmx 2 uses
``HX-Trigger-After-Settle`` and managed htmx 4 uses an inert HTML marker.
RFC 017 focus/live-region policy is the accessibility input; this module does
not invent a competing contract system.
"""

from __future__ import annotations

import hashlib
import html
import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from chirp.shell_regions import (
    ANNOUNCEMENTS_ELEMENT_ID,
    DOCUMENT_TITLE_ELEMENT_ID,
    FOCUS_FALLBACK_DEFAULT,
)

if TYPE_CHECKING:
    from chirp.http.response import Response

__all__ = [
    "ANNOUNCEMENTS_ELEMENT_ID",
    "CHIRP_FOCUS_EVENT",
    "DOCUMENT_TITLE_ELEMENT_ID",
    "FOCUS_FALLBACK_DEFAULT",
    "AnnouncementHandoff",
    "FocusHandoff",
    "HypermediaHandoff",
    "TitleHandoff",
    "announce_oob_html",
    "apply_handoff",
    "focus_trigger_payload",
    "handoff_oob_html",
    "title_oob_html",
]

CHIRP_FOCUS_EVENT = "chirp:focus"
_FOCUS_HEADER = "HX-Trigger-After-Settle"


@dataclass(frozen=True, slots=True)
class FocusHandoff:
    """Focus destination after an HTMX settle (or full-page equivalent).

    ``target`` is a CSS selector for the preferred focus destination.
    ``fallback`` is used when the target is missing (default ``#main``, which
    Chirp shells mark ``tabindex="-1"`` when they own an outlet).
    """

    target: str | None = None
    fallback: str = FOCUS_FALLBACK_DEFAULT


@dataclass(frozen=True, slots=True)
class TitleHandoff:
    """Document title update, optionally paired with history headers."""

    title: str
    element_id: str = DOCUMENT_TITLE_ELEMENT_ID
    push_url: str | bool | None = None
    replace_url: str | bool | None = None


@dataclass(frozen=True, slots=True)
class AnnouncementHandoff:
    """Live-region announcement payload for HTMX OOB (or full-page seed)."""

    message: str
    politeness: Literal["polite", "assertive"] = "polite"
    region_id: str = ANNOUNCEMENTS_ELEMENT_ID


@dataclass(frozen=True, slots=True)
class HypermediaHandoff:
    """Bundle of Chirp-owned handoff intents for one response."""

    focus: FocusHandoff | None = None
    title: TitleHandoff | None = None
    announcement: AnnouncementHandoff | None = None


def focus_trigger_payload(focus: FocusHandoff) -> dict[str, Any]:
    """Return the ``HX-Trigger-After-Settle`` payload for ``chirp:focus``."""
    return {
        CHIRP_FOCUS_EVENT: {
            "target": focus.target or "",
            "fallback": focus.fallback or FOCUS_FALLBACK_DEFAULT,
        }
    }


def title_oob_html(title: TitleHandoff | str, *, element_id: str | None = None) -> str:
    """Render a ``<title>`` OOB fragment for document title updates."""
    if isinstance(title, str):
        text = title
        eid = element_id or DOCUMENT_TITLE_ELEMENT_ID
    else:
        text = title.title
        eid = element_id or title.element_id
    return (
        f'<title id="{html.escape(eid, quote=True)}" hx-swap-oob="true">{html.escape(text)}</title>'
    )


def announce_oob_html(
    announcement: AnnouncementHandoff | str,
    *,
    politeness: Literal["polite", "assertive"] = "polite",
    region_id: str = ANNOUNCEMENTS_ELEMENT_ID,
) -> str:
    """Render a live-region OOB fragment that replaces announcement text."""
    if isinstance(announcement, str):
        msg = announcement
        live = politeness
        rid = region_id
    else:
        msg = announcement.message
        live = announcement.politeness
        rid = announcement.region_id
    return (
        f'<div id="{html.escape(rid, quote=True)}" '
        f'data-chirp-live-region role="status" '
        f'aria-live="{html.escape(live, quote=True)}" aria-atomic="true" '
        f'hx-swap-oob="innerHTML">{html.escape(msg)}</div>'
    )


def handoff_oob_html(handoff: HypermediaHandoff) -> str:
    """Concatenate OOB markup for title and announcement handoffs."""
    parts: list[str] = []
    if handoff.title is not None:
        parts.append(title_oob_html(handoff.title))
    if handoff.announcement is not None:
        parts.append(announce_oob_html(handoff.announcement))
    return "\n".join(parts)


def apply_handoff(response: Response, handoff: HypermediaHandoff) -> Response:
    """Apply handoff headers and append OOB markup to a buffered Response.

    Full-page responses still receive title OOB (harmless no-op if the element
    is already the document title) and announcement OOB when requested. Focus
    and history headers are HTMX-oriented; plain navigations ignore them.
    Apply the handoff before encoding the body so managed htmx 4 can receive
    its focus marker in the HTML.
    """
    result = response
    if handoff.focus is not None:
        result = replace(
            result.with_hx_trigger_after_settle(focus_trigger_payload(handoff.focus)),
            _focus_handoff=handoff.focus,
        )
    if handoff.title is not None:
        if handoff.title.push_url is not None:
            result = result.with_hx_push_url(handoff.title.push_url)
        if handoff.title.replace_url is not None:
            result = result.with_hx_replace_url(handoff.title.replace_url)
    oob = handoff_oob_html(handoff)
    return _append_markup(result, oob) if oob else result


def _append_markup(response: Response, markup: str) -> Response:
    body = response.body
    if isinstance(body, bytes):
        separator = b"\n" if body and not body.endswith(b"\n") else b""
        return replace(response, body=body + separator + markup.encode("utf-8"))
    text = body if isinstance(body, str) else str(body)
    sep = "\n" if text and not text.endswith("\n") else ""
    return replace(response, body=text + sep + markup)


def _without_focus_content_length(response: Response) -> Response:
    # The sender owns Content-Length, including when conditional GET drops the body.
    if response.header("Content-Length") is None:
        return response
    headers = tuple((n, v) for n, v in response.headers if n.lower() != "content-length")
    return replace(response, headers=headers)


def _prepare_htmx4_focus_handoff(response: Response) -> Response:
    """Render only the response helper's own focus instruction for managed htmx 4."""
    focus = response._focus_handoff
    if focus is None:
        return response

    payload = focus_trigger_payload(focus)
    header = (_FOCUS_HEADER, json.dumps(payload))
    if header not in response.headers:
        # The application supplied or merged another timing event. Let the
        # response boundary diagnose the unsupported header as usual.
        return response
    headers = list(response.headers)
    headers.remove(header)
    result = replace(
        response,
        headers=tuple(headers),
        _focus_handoff=None,
    ).with_vary("HX-Request", "HX-Request-Type")
    result = _without_focus_content_length(result)
    if (
        result.content_type.split(";", 1)[0].strip().lower() != "text/html"
        or result.status < 200
        or result.status in {204, 205, 206, 304}
        or result.header("Content-Range") is not None
        or any(
            value.strip().lower() != "identity"
            for name, value in result.headers
            if name.lower() == "content-encoding"
        )
    ):
        return result

    detail = payload[CHIRP_FOCUS_EVENT]
    target = html.escape(detail["target"], quote=True)
    fallback = html.escape(detail["fallback"], quote=True)
    result = _append_markup(
        result,
        '<div hx-swap-oob="beforeend:body">'
        f'<template data-chirp-focus-target="{target}" data-chirp-focus-fallback="{fallback}">'
        "</template></div>",
    )
    return _finalize_htmx4_focus_handoff(replace(result, _focus_handoff_rendered=True))


def _finalize_htmx4_focus_handoff(response: Response) -> Response:
    """Keep validators and framing consistent with the bytes carrying focus."""
    if not response._focus_handoff_rendered:
        return response

    if response.status < 200 or response.status in {204, 205, 304}:
        return _without_focus_content_length(response).with_vary("HX-Request", "HX-Request-Type")

    # Cache middleware can store the selected representation, and outer
    # middleware can still encode the body or attach a validator after routing.
    # Recompute a supplied validator against the selected bytes at both stages.
    stale_fields = {
        "accept-ranges",
        "content-digest",
        "content-length",
        "content-md5",
        "digest",
        "etag",
        "last-modified",
        "repr-digest",
    }
    headers = tuple((n, v) for n, v in response.headers if n.lower() not in stale_fields)
    etag = response.header("ETag")
    if etag is not None or response.header("Last-Modified") is not None:
        digest = hashlib.blake2b(response.body_bytes, digest_size=16)
        for name, value in headers:
            if name.lower() == "content-encoding":
                digest.update(b"\0" + value.encode("latin-1"))
        tag = f'"chirp-focus-{digest.hexdigest()}"'
        if etag is not None and etag.startswith("W/"):
            tag = "W/" + tag
        headers += (("ETag", tag),)
    return replace(response, headers=headers).with_vary("HX-Request", "HX-Request-Type")
