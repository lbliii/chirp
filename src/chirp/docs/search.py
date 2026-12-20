"""Simple keyword search over documentation pages.

No external dependencies.  Ranks results by weighted keyword frequency:
title matches score higher than body matches.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import NamedTuple

from chirp.docs.models import DocPage

_TITLE_WEIGHT = 3
_BODY_WEIGHT = 1


def keyword_search(
    pages: tuple[DocPage, ...],
    query: str,
) -> tuple[DocPage, ...]:
    """Return pages matching *query*, ranked by relevance.

    Matching is case-insensitive.  Each whitespace-separated token in
    *query* is searched independently — a page must contain **all**
    tokens to match (AND semantics).

    Ranking: each token occurrence in the title scores 3 points, each
    occurrence in the raw body scores 1 point.
    """
    if not query or not query.strip():
        return ()

    return _rank(_score(pages, query.lower().split()))


def _score(pages: tuple[DocPage, ...], tokens: list[str]) -> list[tuple[float, DocPage]]:
    scored: list[tuple[float, DocPage]] = []

    for page in pages:
        if page.metadata.draft:
            continue
        title_lower = page.title.lower()
        body_lower = page.raw.lower()

        # All tokens must appear somewhere (AND)
        if not all(t in title_lower or t in body_lower for t in tokens):
            continue

        score = 0.0
        for t in tokens:
            score += title_lower.count(t) * _TITLE_WEIGHT
            score += body_lower.count(t) * _BODY_WEIGHT

        scored.append((score, page))

    return scored


def _rank(scored: list[tuple[float, DocPage]]) -> tuple[DocPage, ...]:
    scored.sort(key=lambda sp: sp[0], reverse=True)
    return tuple(page for _, page in scored)


# Bound both keys and page references per mounted snapshot. Never copy bodies.
_MAX_QUERIES = 32
_MAX_QUERY_LENGTH = 128
_MAX_MATCHES = 1024


class _Matches(NamedTuple):
    candidates: tuple[DocPage, ...]
    ranked: tuple[DocPage, ...]


class _SearchCache:
    """Reuse recent searches within one immutable docs snapshot."""

    def __init__(self, pages: tuple[DocPage, ...]) -> None:
        self._pages = pages
        self._recent: OrderedDict[str, _Matches] = OrderedDict()
        self._lock = threading.Lock()

    def search(self, query: str) -> tuple[DocPage, ...]:
        if not query or len(query) > _MAX_QUERY_LENGTH:
            return keyword_search(self._pages, query)
        tokens = query.lower().split()
        if not tokens:
            return ()
        key = " ".join(tokens)

        with self._lock:
            if hit := self._recent.get(key):
                self._recent.move_to_end(key)
                return hit.ranked

            # Extending the last substring or adding AND terms can only
            # remove matches. Keep the original order for ties on rescoring.
            pages = self._pages
            for prefix, matches in self._recent.items():
                if len(matches.candidates) < len(pages) and key.startswith(prefix):
                    pages = matches.candidates

        # Never serialize full-text scans or hold the lock while sorting.
        scored = _score(pages, tokens)
        if len(scored) > _MAX_MATCHES:
            return _rank(scored)
        candidates = tuple(page for _, page in scored)
        ranked = _rank(scored)
        with self._lock:
            self._recent[key] = _Matches(candidates, ranked)
            if len(self._recent) > _MAX_QUERIES:
                self._recent.popitem(last=False)
        return ranked
