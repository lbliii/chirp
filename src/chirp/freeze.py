"""Freeze — render routes to static HTML files.

Walks the app's route table after freeze, renders each freezable URL
through the full ASGI middleware stack via TestClient, and writes the
output to disk.

URLs in the frozen HTML are rewritten from absolute (``/about``) to
relative (``../about/``) so the output works on any static host —
S3, GitHub Pages, Cloudflare, or plain ``file://`` — without a
server to resolve clean URLs.
"""

import html as _html
import json
import logging
import re
import shutil
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from chirp.app.diagnostics import route_table
from chirp.server.fragment_dispatch import fragment_url

if TYPE_CHECKING:
    from collections.abc import Callable

    from kida import Environment
    from kida import Template as KidaTemplate

    from chirp.app import App
    from chirp.live_blocks import LiveBlockSpec

_logger = logging.getLogger(__name__)

_PARAM_RE = re.compile(r"\{(\w+)(?::\w+)?\}")

# Attributes that can contain internal URL paths.
_URL_ATTR_RE = re.compile(r'(href|action|hx-get|hx-post|hx-put|hx-delete|hx-patch)="(/[^"]*)"')


@dataclass(frozen=True, slots=True)
class FreezeResult:
    """Summary of a freeze run."""

    pages_written: int
    pages_skipped: int
    errors: list[str] = field(default_factory=list)
    urls: tuple[str, ...] = ()
    elapsed: float = 0.0


# ---------------------------------------------------------------------------
# Render-time search contributions
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BlockEntry:
    """One addressable section inside a ``SearchEntry``.

    Block-grained entries enable deep-linking search results to
    ``#anchor`` targets rather than only page URLs.  ``body`` should be
    plain text (tags stripped) for direct match scoring.
    """

    block_id: str
    heading: str
    body: str
    anchor: str
    depth: int


@dataclass(frozen=True, slots=True)
class SearchEntry:
    """Structured search data captured at render time.

    Route handlers call :func:`search_contribute` during freeze to
    register structured metadata for the current page.  This bypasses
    HTML scraping entirely — category, tags, TOC, and description
    survive from the template context to the search index.
    """

    url: str
    title: str
    description: str = ""
    category: str = ""
    tags: frozenset[str] = frozenset()
    toc: tuple[dict[str, Any], ...] = ()
    template_name: str = ""
    body: str = ""
    blocks: tuple[BlockEntry, ...] = ()


_search_entries: ContextVar[list[SearchEntry] | None] = ContextVar(
    "chirp_freeze_search", default=None
)


def collecting_search_entries() -> bool:
    """Let built-in handlers skip preparing contributions outside static export."""
    return _search_entries.get() is not None


def search_contribute(entry: SearchEntry) -> None:
    """Register a search contribution for the current freeze render.

    No-op outside of freeze (the ContextVar defaults to ``None``).
    """
    bucket = _search_entries.get(None)
    if bucket is not None:
        bucket.append(entry)


def _url_to_file_path(url: str, output_dir: Path) -> Path:
    """Map a URL path to an output file path.

    ``/docs/get-started/`` → ``output_dir/docs/get-started/index.html``
    ``/`` → ``output_dir/index.html``
    """
    stripped = url.strip("/")
    parts = [part for part in stripped.split("/") if part]
    if any(part in {".", ".."} for part in parts):
        msg = f"Freeze URL {url!r} contains '.' or '..' path segments."
        raise ValueError(msg)
    candidate = output_dir.joinpath(*parts, "index.html") if parts else output_dir / "index.html"
    output_root = output_dir.resolve()
    resolved = candidate.resolve()
    if not resolved.is_relative_to(output_root):
        msg = f"Freeze URL {url!r} maps outside output directory {output_dir}."
        raise ValueError(msg)
    return candidate


def _expand_params(route_path: str, params: dict[str, str]) -> str:
    """Replace ``{name}`` or ``{name:type}`` placeholders with values."""

    def _replace(m: re.Match[str]) -> str:
        return params[m.group(1)]

    return _PARAM_RE.sub(_replace, route_path)


def _make_relative(from_url: str, to_url: str) -> str:
    """Convert an absolute URL to a relative path to ``index.html``.

    Both arguments are absolute paths (e.g. ``/articles/foo``).
    The result is relative from the directory containing
    ``from_url/index.html`` and points to ``to_url/index.html``
    so that ``file://`` browsing works (no server-side index
    resolution needed).

    Examples::

        _make_relative("/articles/foo", "/about")
            # "../../about/index.html"
        _make_relative("/articles/foo", "/")
            # "../../index.html"
        _make_relative("/", "/about")
            # "about/index.html"
    """
    from_depth = len(from_url.strip("/").split("/")) if from_url.strip("/") else 0
    target = to_url.strip("/")
    prefix = "../" * from_depth
    if target:
        return prefix + target + "/index.html"
    return prefix + "index.html" if prefix else "index.html"


def _relativize_html(html: str, page_url: str, known_urls: frozenset[str]) -> str:
    """Rewrite absolute URL paths in *html* to relative paths.

    Only rewrites paths that match *known_urls* (the set of frozen
    pages).  External URLs, anchors, and unknown paths are left
    untouched.
    """

    def _replace(m: re.Match[str]) -> str:
        attr = m.group(1)
        url = m.group(2)
        # Split off fragment (#section) and query (?q=foo).
        bare = url.split("?")[0].split("#")[0]
        # Normalize: "/about" and "/about/" should both match.
        normalized = "/" + bare.strip("/") if bare != "/" else "/"
        if normalized not in known_urls:
            return m.group(0)
        relative = _make_relative(page_url, normalized)
        # Reattach fragment/query if present.
        suffix = url[len(bare) :]
        return f'{attr}="{relative}{suffix}"'

    return _URL_ATTR_RE.sub(_replace, html)


# ---------------------------------------------------------------------------
# Static search — client-side search for frozen output
# ---------------------------------------------------------------------------

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.DOTALL | re.IGNORECASE)
_ARTICLE_RE = re.compile(r"<article[^>]*>(.*?)</article>", re.DOTALL | re.IGNORECASE)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")

# Inline JS that powers client-side search on frozen pages.
# Reads the index from window.__chirp_search (loaded via <script src>),
# removes hx-* attrs from the search input (no live server), and filters
# results on keypress with a 300ms debounce.
_STATIC_SEARCH_JS = r"""(function(){
  var data=window.__chirp_search;if(!data)return;
  var entries=data.entries||data;
  var facets=data.facets||{};
  var inp=document.querySelector('.chirp-docs-search input[name="q"]');if(!inp)return;
  ['hx-get','hx-target','hx-swap','hx-trigger','hx-sync'].forEach(function(a){inp.removeAttribute(a)});
  var d=__DEPTH__,base='../'.repeat(d),timer,activeCat='';

  /* Build facet UI if categories exist */
  var facetHtml='';
  if(facets.category&&facets.category.length){
    facetHtml='<div class="chirp-search-facets"><select class="chirp-search-cat"><option value="">All categories</option>';
    facets.category.forEach(function(c){facetHtml+='<option value="'+esc(c)+'">'+esc(c)+'</option>';});
    facetHtml+='</select></div>';
    inp.parentNode.insertAdjacentHTML('afterend',facetHtml);
    var sel=inp.parentNode.parentNode.querySelector('.chirp-search-cat');
    if(sel)sel.addEventListener('change',function(){activeCat=this.value;doSearch();});
  }

  inp.addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(doSearch,300)});
  function doSearch(){
    var q=inp.value.toLowerCase().trim(),el=document.getElementById('doc_list');if(!el)return;
    if(!q&&!activeCat){el.innerHTML='<p class="chirp-docs-no-results">Type to search documentation.</p>';return}

    /* Score pages + best-matching block for each.  When a block's score
       is at least as good as the page-level score, the block wins — the
       result links to #anchor for deep-linking to that section. */
    var scored=[];
    entries.forEach(function(p){
      if(activeCat&&(p.c||'')!==activeCat)return;
      if(!q){scored.push({s:1,p:p});return;}
      var tl=p.t.toLowerCase(),dl=(p.d||'').toLowerCase(),bdl=(p.body||'').toLowerCase(),ps=0;
      if(tl.includes(q))ps+=5;
      if(dl.includes(q))ps+=3;
      if(bdl.includes(q))ps+=1;
      var bestBlock=null,bestScore=0;
      if(p.blocks){
        for(var j=0;j<p.blocks.length;j++){
          var b=p.blocks[j];
          var hs=(b.h||'').toLowerCase(),bs=(b.b||'').toLowerCase(),s=0;
          if(hs.includes(q))s+=4;
          if(bs.includes(q))s+=1;
          if(s>bestScore){bestScore=s;bestBlock=b;}
        }
      }
      if(bestBlock&&bestScore>=ps)scored.push({s:bestScore+ps,p:p,block:bestBlock});
      else if(ps>0)scored.push({s:ps,p:p});
    });
    scored.sort(function(a,b){return b.s-a.s;});

    var h='';
    if(q)h+='<h2>Results for \u201c'+esc(q)+'\u201d</h2>';
    else if(activeCat)h+='<h2>'+esc(activeCat)+'</h2>';
    if(!scored.length){el.innerHTML=h+'<p class="chirp-docs-no-results">No pages found.</p>';return}
    h+='<ul>';
    for(var i=0;i<scored.length;i++){
      var r=scored[i],p=r.p;
      var href=base+p.u+(r.block&&r.block.a?'#'+r.block.a:'');
      h+='<li><a href="'+href+'">';
      if(r.block){
        h+='<strong>'+esc(p.t)+' \u203a '+esc(r.block.h||'')+'</strong>';
        if(r.block.b)h+='<span>'+esc(r.block.b.substring(0,150))+'</span>';
      }else{
        h+='<strong>'+esc(p.t)+'</strong>';
        if(p.d)h+='<span>'+esc(p.d)+'</span>';
      }
      if(p.c)h+='<small class="chirp-search-cat-label">'+esc(p.c)+'</small>';
      h+='</a></li>';
    }
    el.innerHTML=h+'</ul>';
  }
  function esc(s){var e=document.createElement('span');e.textContent=s;return e.innerHTML}
})();"""


def _page_depth(url: str) -> int:
    """Return the directory depth of a URL path (for relative path computation)."""
    stripped = url.strip("/")
    return len(stripped.split("/")) if stripped else 0


_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL | re.IGNORECASE)


def _extract_title(html: str) -> str:
    """Extract the page title from <title> or first <h1>."""
    m = _TITLE_RE.search(html)
    if m:
        return _TAG_STRIP_RE.sub("", m.group(1)).strip()
    m = _H1_RE.search(html)
    if m:
        return _TAG_STRIP_RE.sub("", m.group(1)).strip()
    return ""


def _extract_snippet(html: str, max_len: int = 200) -> str:
    """Extract a text snippet from the <article> element for search matching."""
    m = _ARTICLE_RE.search(html)
    if not m:
        return ""
    text = _TAG_STRIP_RE.sub(" ", m.group(1))
    text = " ".join(text.split())
    return text[:max_len]


def _build_search_index(rendered: list[tuple[str, str]]) -> list[dict[str, str]]:
    """Build a search index from rendered (url, html) pairs.

    Each entry has ``u`` (relative file path), ``t`` (title), and
    optionally ``d`` (text snippet for full-text matching).
    """
    index: list[dict[str, str]] = []
    for url, html in rendered:
        title = _extract_title(html)
        if not title:
            continue
        stripped = url.strip("/")
        file_path = (stripped + "/index.html") if stripped else "index.html"
        entry: dict[str, str] = {"u": file_path, "t": title}
        snippet = _extract_snippet(html)
        if snippet:
            entry["d"] = snippet
        index.append(entry)
    return index


def _build_rich_search_index(
    contributions: list[SearchEntry],
    rendered: list[tuple[str, str]],
) -> dict[str, Any]:
    """Build a structured search manifest from render-time contributions.

    Pages that contributed structured data via :func:`search_contribute`
    get full metadata (category, tags, TOC, description).  Pages without
    contributions fall back to HTML scraping for title + snippet.

    The manifest format (v2)::

        {
            "version": 2,
            "facets": {"category": [...], "tags": [...]},
            "entries": [{"u", "t", "d", "c", "tags", "toc", "body", "blocks"}, ...]
        }

    Each block entry has ``{"id", "h", "b", "a", "d"}`` for block id,
    heading, plain-text body, anchor (href fragment), and heading depth.

    Version 2 is a superset of v1: readers that ignore ``blocks`` behave
    identically to v1 readers.
    """
    entries: list[dict[str, Any]] = []
    contributed_urls: set[str] = set()

    for contrib in contributions:
        normalized = "/" + contrib.url.strip("/") if contrib.url != "/" else "/"
        contributed_urls.add(normalized)
        contributed_urls.add(contrib.url)
        stripped = contrib.url.strip("/")
        file_path = (stripped + "/index.html") if stripped else "index.html"
        entry: dict[str, Any] = {"u": file_path, "t": contrib.title}
        if contrib.description:
            entry["d"] = contrib.description
        if contrib.category:
            entry["c"] = contrib.category
        if contrib.tags:
            entry["tags"] = sorted(contrib.tags)
        if contrib.toc:
            entry["toc"] = list(contrib.toc)
        if contrib.body:
            entry["body"] = contrib.body
        if contrib.blocks:
            entry["blocks"] = [
                {
                    "id": b.block_id,
                    "h": b.heading,
                    "b": b.body,
                    "a": b.anchor,
                    "d": b.depth,
                }
                for b in contrib.blocks
            ]
        entries.append(entry)

    # Fallback: pages without contributions get HTML-scraped entries.
    for url, html in rendered:
        normalized = "/" + url.strip("/") if url != "/" else "/"
        if normalized in contributed_urls:
            continue
        title = _extract_title(html)
        if not title:
            continue
        stripped = url.strip("/")
        file_path = (stripped + "/index.html") if stripped else "index.html"
        entry = {"u": file_path, "t": title}
        snippet = _extract_snippet(html)
        if snippet:
            entry["d"] = snippet
        entries.append(entry)

    # Extract facets from contributed entries.
    categories = sorted({c.category for c in contributions if c.category})
    tags = sorted({t for c in contributions for t in c.tags})
    facets: dict[str, list[str]] = {}
    if categories:
        facets["category"] = categories
    if tags:
        facets["tags"] = tags

    return {"version": 2, "facets": facets, "entries": entries}


_HREF_RE = re.compile(r'<a\s+[^>]*?href="(/[^"]*)"', re.IGNORECASE)


def _extract_internal_hrefs(html: str, known_urls: frozenset[str]) -> list[str]:
    """Return the set of internal URLs referenced by ``<a href>`` in *html*.

    Fragments (``#section``) and query strings (``?x=1``) are stripped
    before matching against *known_urls*.  External links (``https:``,
    ``mailto:``) are not captured because the regex anchors on ``href="/`` .
    """
    seen: dict[str, None] = {}  # preserves insertion order for determinism tests
    for m in _HREF_RE.finditer(html):
        url = m.group(1)
        bare = url.split("#", 1)[0].split("?", 1)[0]
        normalized = "/" + bare.strip("/") if bare != "/" else "/"
        if normalized in known_urls and normalized not in seen:
            seen[normalized] = None
    return list(seen)


def _build_xref_graph(
    rendered: list[tuple[str, str]], known_urls: frozenset[str]
) -> dict[str, Any]:
    """Build the cross-reference graph from rendered pages.

    Manifest format::

        {
            "version": 1,
            "pages": {
                "/docs/intro/": {
                    "references": ["/docs/a/", "/docs/b/"],
                    "referenced_by": ["/docs/c/"]
                }
            }
        }

    Lists are sorted alphabetically so the output is deterministic.  Self-
    references are excluded.
    """
    forward: dict[str, list[str]] = {}
    reverse: dict[str, set[str]] = {}
    for url, html in rendered:
        source = "/" + url.strip("/") if url != "/" else "/"
        refs = [r for r in _extract_internal_hrefs(html, known_urls) if r != source]
        forward[source] = refs
        for target in refs:
            reverse.setdefault(target, set()).add(source)

    pages: dict[str, dict[str, list[str]]] = {}
    for source in sorted(forward):
        pages[source] = {
            "references": sorted(forward[source]),
            "referenced_by": sorted(reverse.get(source, set())),
        }
    return {"version": 1, "pages": pages}


def _inject_static_search(html: str, depth: int, index_path: str) -> str:
    """Inject the client-side search script into a frozen HTML page.

    Only injects if the page contains a ``.chirp-docs-search`` input.
    Uses a ``<script src>`` for the index (works on ``file://``) and
    an inline script for the search logic.
    """
    if "chirp-docs-search" not in html:
        return html
    src_tag = f'<script src="{index_path}"></script>'
    js = _STATIC_SEARCH_JS.replace("__DEPTH__", str(depth))
    inline = f'<script data-chirp="static-search">{js}</script>'
    scripts = f"\n{src_tag}\n{inline}"
    if "</body>" in html:
        return html.replace("</body>", f"{scripts}\n</body>")
    # Pages without <body> (e.g. fragment-composed docs pages): append.
    return html + scripts


def _enumerate_urls(app: App) -> tuple[list[str], list[str], list[str]]:
    """Classify routes and expand parameterized ones.

    Returns (urls, skipped_reasons, warnings).
    """
    routes = route_table(app)
    if routes is None:
        return [], ["No routes registered"], []

    urls: list[str] = []
    skipped: list[str] = []
    warnings: list[str] = []
    providers = app._mutable_state.freeze_param_providers
    excluded = app._mutable_state.freeze_exclude

    for route in routes:
        if "GET" not in route.methods:
            skipped.append(f"SKIP {route.path} (no GET method)")
            continue

        if route.path in excluded:
            skipped.append(f"SKIP {route.path} (freeze_exclude)")
            continue

        has_params = bool(_PARAM_RE.search(route.path))

        if not has_params:
            urls.append(route.path)
        else:
            provider = providers.get(route.path)
            if provider is None:
                warnings.append(
                    f"WARN {route.path}: parameterized route has no freeze_params provider, skipping"
                )
                skipped.append(f"SKIP {route.path} (no freeze_params)")
                continue
            param_sets = provider()
            for params in param_sets:
                expanded = _expand_params(route.path, params)
                urls.append(expanded)

    return urls, skipped, warnings


def _live_blocks_for_url(app: App, url: str) -> tuple[LiveBlockSpec, ...]:
    """Resolve concrete export URLs against the registered route pattern."""
    live_blocks = app._mutable_state.live_blocks
    router = app._runtime_state.router
    if not live_blocks or router is None:
        return ()
    try:
        match = router.match("GET", url)
    except Exception:
        return ()
    return tuple(spec for spec in live_blocks.values() if spec.route == match.route.path)


def _live_placeholder_html(url: str, spec: LiveBlockSpec) -> str:
    """Render the htmx placeholder that replaces a live block in frozen HTML."""
    href = fragment_url(url, spec.block)
    inner = spec.skeleton if spec.skeleton is not None else ""
    return (
        f'<div hx-get="{_html.escape(href, quote=True)}" '
        f'hx-trigger="{_html.escape(spec.trigger, quote=True)}" '
        f'hx-swap="{_html.escape(spec.swap, quote=True)}" '
        f'hx-target="this" '
        f'data-chirp-live="{_html.escape(spec.block, quote=True)}">'
        f"{inner}</div>"
    )


@dataclass(frozen=True, slots=True)
class _LiveSpan:
    start: int
    end: int
    spec: LiveBlockSpec


def _unique_offset(text: str, part: str) -> int | None:
    start = text.find(part)
    if start < 0 or text.find(part, start + 1) >= 0:
        return None
    return start


def _live_spans(
    template: KidaTemplate,
    context: dict[str, Any],
    leaf: str,
    root_block: str | None,
    specs: tuple[LiveBlockSpec, ...],
) -> list[_LiveSpan]:
    """Verify each named override against the leaf that actually rendered."""
    nonce = uuid4().hex
    markers = {spec.block: f"<!--{nonce}-{i}-->" for i, spec in enumerate(specs)}
    witness = template.render_with_blocks(markers, context)

    # Filesystem layout composition renders one named root from the leaf.
    # Establish that root's boundaries in the witness's full-template coordinates.
    prefix = suffix = ""
    if root_block is not None:
        root_marker = f"<!--{nonce}-root-->"
        root_witness = template.render_with_blocks({root_block: root_marker}, context)
        if _unique_offset(root_witness, root_marker) is None:
            raise ValueError(f"cannot identify one rendered page block '{root_block}'")
        prefix, _, suffix = root_witness.partition(root_marker)

    expected = prefix + leaf + suffix
    locations = []
    for spec in specs:
        marker = markers[spec.block]
        offset = _unique_offset(witness, marker)
        if offset is None:
            raise ValueError(
                f"block '{spec.block}' must occur once in the rendered page and outside "
                "other declared live blocks"
            )
        locations.append((offset, marker, spec))

    spans: list[_LiveSpan] = []
    old_end = new_end = 0
    for offset, marker, spec in sorted(locations, key=lambda item: item[0]):
        gap = witness[old_end:offset]
        body = leaf if spec.block == root_block else template.render_block(spec.block, context)
        if not body:
            raise ValueError(f"block '{spec.block}' rendered empty")
        start = new_end + len(gap)
        end = start + len(body)
        if (
            not expected.startswith(gap, new_end)
            or not expected.startswith(body, start)
            or start < len(prefix)
            or end > len(prefix) + len(leaf)
        ):
            raise ValueError(f"cannot verify block '{spec.block}' against the rendered page")
        spans.append(_LiveSpan(start - len(prefix), end - len(prefix), spec))
        old_end = offset + len(marker)
        new_end = end
    if expected[new_end:] != witness[old_end:]:
        raise ValueError("the template changed while verifying its live blocks")
    return spans


def _map_insertion(
    spans: list[_LiveSpan], earliest: int, latest: int, extra: int
) -> list[_LiveSpan]:
    located = []
    for span in spans:
        if latest <= span.start:
            shift = extra
        elif earliest >= span.end:
            shift = 0
        else:
            raise ValueError(f"middleware insertion overlaps live block '{span.spec.block}'")
        located.append(_LiveSpan(span.start + shift, span.end + shift, span.spec))
    return located


def _response_spans(page: str, html: str, spans: list[_LiveSpan]) -> list[_LiveSpan]:
    """Map verified page offsets through wrapping or one middleware insertion."""
    if html == page:
        return spans
    extra = len(html) - len(page)
    if extra <= 0:
        raise ValueError("middleware changed the page around its live blocks")

    # A wrapper preserves one intact page. Overlapping occurrences count too.
    pos = html.find(page)
    if pos >= 0 and html.find(page, pos + 1) >= 0:
        raise ValueError("middleware duplicated the page around its live blocks")
    wrapped = [_LiveSpan(s.start + pos, s.end + pos, s.spec) for s in spans] if pos >= 0 else None

    # The same bytes may also arise from a single insertion. All explanations
    # must agree on every block's final position, including the wrapping case.
    latest = next((i for i, c in enumerate(page) if html[i] != c), len(page))
    common_suffix = next((i for i, c in enumerate(reversed(page)) if html[-i - 1] != c), len(page))
    earliest = len(page) - common_suffix
    if earliest <= latest:
        inserted = _map_insertion(spans, earliest, latest, extra)
        if wrapped is not None and inserted != wrapped:
            raise ValueError(
                "middleware wrapping and insertion give different live block positions"
            )
        return inserted
    if wrapped is not None:
        return wrapped
    raise ValueError("middleware changed the page around its live blocks")


@dataclass(slots=True)
class _LivePageCapture:
    url: str
    env: Environment | None
    specs: tuple[LiveBlockSpec, ...]
    page: str | None = None
    spans: list[_LiveSpan] = field(default_factory=list)
    error: str | None = None
    insertions: list[tuple[str, int, str]] = field(default_factory=list)

    def record(
        self,
        template_name: str,
        context: dict[str, Any],
        leaf: str,
        page: str,
        root_block: str | None,
        compose_witness: Callable[[str], str] | None,
    ) -> None:
        if self.page is not None:
            self.error = "multiple page renders found for this route"
            return
        self.page = page
        if self.env is None:
            self.error = "no template environment is available"
            return
        # Extra verification renders must not contribute to the search manifest
        # or alter the real render's signal subscriptions.
        from chirp.realtime.signal_globals import reset_referenced, restore_referenced
        from chirp.templating.integration import _render_capture

        search_token = _search_entries.set(None)
        signal_token = reset_referenced()
        capture_token = _render_capture.set(None)
        try:
            spans = _live_spans(
                self.env.get_template(template_name), context, leaf, root_block, self.specs
            )
            offset = 0
            if compose_witness is not None:
                marker = f"<!--{uuid4().hex}-content-->"
                witness = compose_witness(marker)
                pos = _unique_offset(witness, marker)
                if pos is None or page != witness[:pos] + leaf + witness[pos + len(marker) :]:
                    self.error = (
                        f"cannot verify the content slot for template '{template_name}' "
                        "in its composed layouts"
                    )
                    return
                offset = pos
            self.spans = [_LiveSpan(s.start + offset, s.end + offset, s.spec) for s in spans]
        except Exception as exc:
            self.error = f"template '{template_name}': {exc}"
        finally:
            _render_capture.reset(capture_token)
            restore_referenced(signal_token)
            _search_entries.reset(search_token)

    def rewrite(self, html: str, errors: list[str]) -> str:
        problem = self.error
        spans = self.spans
        if self.page is None:
            problem = "no full-page template render found"
        elif problem is None:
            try:
                page = self.page
                for before, offset, after in self.insertions:
                    spans = _response_spans(page, before, spans)
                    spans = _map_insertion(spans, offset, offset, len(after) - len(before))
                    page = after
                spans = _response_spans(page, html, spans)
            except ValueError as exc:
                problem = str(exc)
        if problem is not None:
            names = ", ".join(spec.block for spec in self.specs)
            errors.append(
                f"LIVE_BLOCK {self.url} ({names}): {problem}. Check the declared blocks and page output."
            )
            return html
        parts = []
        last = 0
        for span in spans:
            parts.extend((html[last : span.start], _live_placeholder_html(self.url, span.spec)))
            last = span.end
        parts.append(html[last:])
        return "".join(parts)


async def freeze(
    app: App,
    output_dir: Path,
    *,
    exclude: list[str] | None = None,
) -> FreezeResult:
    """Freeze the app to static HTML files.

    Renders every freezable GET route through the full ASGI stack
    and writes the output to *output_dir*.
    """
    from chirp.middleware.inject import _html_insertions
    from chirp.testing.client import TestClient

    t0 = time.monotonic()
    app.freeze()

    urls, skipped, warnings = _enumerate_urls(app)
    for w in warnings:
        _logger.warning(w)

    exclude_set = set(exclude) if exclude else set()
    filtered_urls: list[str] = []
    for url in urls:
        if any(url.startswith(pat) or url == pat for pat in exclude_set):
            skipped.append(f"SKIP {url} (excluded)")
        else:
            filtered_urls.append(url)

    output_dir.mkdir(parents=True, exist_ok=True)

    errors: list[str] = []
    # Phase 1: render all pages, collect HTML in memory.
    # Activate the search contribution ContextVar so route handlers can
    # register structured metadata during rendering.
    from chirp.templating.integration import _render_capture

    contributions: list[SearchEntry] = []
    token = _search_entries.set(contributions)
    rendered: list[tuple[str, str]] = []  # (url, html)
    live_pages: dict[str, str] = {}

    try:
        async with TestClient(app) as client:
            for url in filtered_urls:
                specs = _live_blocks_for_url(app, url)
                capture = (
                    _LivePageCapture(url, app._runtime_state.kida_env, specs) if specs else None
                )
                capture_token = _render_capture.set(capture.record if capture is not None else None)
                insertion_token = _html_insertions.set(capture.insertions if capture else None)
                try:
                    response = await client.get(url)
                except Exception as exc:
                    errors.append(f"ERROR {url}: {exc}")
                    _logger.exception("Failed to render %s", url)
                    continue
                finally:
                    _html_insertions.reset(insertion_token)
                    _render_capture.reset(capture_token)

                if response.status != 200:
                    errors.append(f"ERROR {url}: status {response.status}")
                    _logger.warning("Non-200 for %s: %s", url, response.status)
                    continue

                ct = response.content_type or ""
                if "text/html" not in ct:
                    skipped.append(f"SKIP {url} (content-type: {ct})")
                    continue

                html = response.text
                rendered.append((url, html))
                if capture is not None:
                    live_pages[url] = capture.rewrite(html, errors)
    finally:
        _search_entries.reset(token)

    # Phase 2: rewrite absolute URLs → relative, inject static search, write to disk.
    known_urls = frozenset("/" + u.strip("/") if u != "/" else "/" for u, _ in rendered)
    written_urls: list[str] = []

    # Build search index — rich manifest if contributions exist, flat fallback otherwise.
    if contributions:
        manifest = _build_rich_search_index(contributions, rendered)
    else:
        manifest = _build_search_index(rendered)
    index_js = "window.__chirp_search=" + json.dumps(manifest, separators=(",", ":")) + ";"
    (output_dir / "_search-index.js").write_text(index_js)

    # Cross-link graph — deterministic JSON mapping each page to its
    # internal references and who references it.  Written even when the
    # graph is empty so downstream tooling has a stable artifact.
    xref = _build_xref_graph(rendered, known_urls)
    (output_dir / "_xref.json").write_text(json.dumps(xref, indent=2, sort_keys=False))

    for url, html in rendered:
        normalized = "/" + url.strip("/") if url != "/" else "/"
        # Rewrite declared live blocks to htmx placeholders before any URL
        # munging — placeholder hx-get values must use absolute paths so
        # they still resolve after we relativize href/action attributes.
        html = live_pages.get(url, html)
        html = _relativize_html(html, normalized, known_urls)
        # Inject client-side search script (no-op if page has no search input).
        depth = _page_depth(url)
        index_rel = "../" * depth + "_search-index.js"
        html = _inject_static_search(html, depth, index_rel)
        try:
            out_path = _url_to_file_path(url, output_dir)
        except ValueError as exc:
            errors.append(f"ERROR {url}: {exc}")
            _logger.warning("Skipping unsafe freeze output path for %s: %s", url, exc)
            continue
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html)
        written_urls.append(url)

    # Copy static assets if configured.
    if app.config.static_dir:
        static_src = Path(app.config.static_dir)
        if static_src.is_dir():
            static_dest = output_dir / "static"
            if static_dest.exists():
                shutil.rmtree(static_dest)
            shutil.copytree(static_src, static_dest)

    elapsed = time.monotonic() - t0
    return FreezeResult(
        pages_written=len(written_urls),
        pages_skipped=len(skipped),
        errors=errors,
        urls=tuple(written_urls),
        elapsed=elapsed,
    )
