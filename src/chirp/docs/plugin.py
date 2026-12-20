"""DocsPlugin — mount documentation as browsable pages at any URL prefix.

Usage::

    from chirp.docs import DocsPlugin

    app.mount("/docs", DocsPlugin(content_dir="./content/docs"))

Registers routes for the index and individual doc pages, a template
loader for default templates, the markdown filter, and a nav template
global.  Fragment navigation works automatically via ``Page``.

When ``autodoc=True``, a startup hook introspects the frozen app and
merges auto-generated API reference pages into the collection.

When ``suspense=True``, doc page routes use Suspense rendering — the
shell (sidebar, nav) renders immediately and the content block streams
in via OOB swap.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from anyio import to_thread
from kida import PackageLoader

from chirp.docs.collection import DocsCollection
from chirp.docs.search import _SearchCache
from chirp.markdown import register_markdown_filter
from chirp.templating.returns import OOB, Fragment, Page, Suspense, Template

if TYPE_CHECKING:
    from collections.abc import Callable

    from chirp.app import App
    from chirp.docs.models import DocPage

_TEMPLATE_NS = "chirp_docs"

_BLOCK_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_WS_RE = re.compile(r"\s+")
_BLOCK_BODY_MAX = 500


def _block_body_text(html: object, max_len: int = _BLOCK_BODY_MAX) -> str:
    """Strip tags + collapse whitespace for plain-text block-match scoring."""
    stripped = _BLOCK_TAG_RE.sub(" ", str(html))
    return _BLOCK_WS_RE.sub(" ", stripped).strip()[:max_len]


type _FileVersions = dict[Path, tuple[int, int, int, int]]


def _file_versions(root: Path) -> _FileVersions:
    versions = {}
    for path in sorted(root.rglob("*.md")):
        stat = path.stat()
        versions[path] = (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    return versions


class _CollectionHolder:
    """Publish one complete snapshot to page, navigation, search and tool readers."""

    def __init__(
        self,
        collection: DocsCollection,
        *,
        reload_root: Callable[[], Path | None] = lambda: None,
        include_drafts: bool = False,
    ) -> None:
        self._reload_root = reload_root
        self._include_drafts = include_drafts
        self._publish(collection)
        self.autodoc: DocsCollection | None = None
        self._lock = threading.Lock()
        self._files: _FileVersions | None = None

    def _publish(self, collection: DocsCollection) -> None:
        # In-flight readers can finish against their old cache without ever
        # inserting those results into the replacement snapshot.
        self.collection = collection
        self._search = _SearchCache(collection._pages)

    def search(self, query: str) -> tuple[DocPage, ...]:
        self.snapshot()
        with self._lock:
            cache = self._search
        return cache.search(query)

    def merge_autodoc(self, autodoc: DocsCollection) -> None:
        with self._lock:
            self.autodoc = autodoc
            self._publish(self.collection.merge(autodoc))

    async def page_snapshot(self) -> DocsCollection:
        if self._reload_root() is None:
            return self.collection
        return await to_thread.run_sync(self.snapshot)

    def snapshot(self) -> DocsCollection:
        """Refresh changed Markdown only, serialized on a worker in debug mode."""
        root = self._reload_root()
        if root is None:
            return self.collection

        with self._lock:
            # An editor can replace a file between discovery and parsing.
            # Retry once without publishing an inconsistent collection.
            for attempt in range(2):
                try:
                    files = _file_versions(root)
                    if files == self._files:
                        return self.collection
                    updated = self._refresh(root, files)
                    if files == _file_versions(root):
                        self._publish(updated)
                        self._files = files
                        return updated
                except FileNotFoundError:
                    if attempt:
                        raise
            raise RuntimeError(f"Docs changed while reloading {root}. Retry the request.")

    def _refresh(self, root: Path, files: _FileVersions) -> DocsCollection:
        from chirp.docs.frontmatter import parse_file

        previous = {p.source_path: p for p in self.collection.list() if p.source_path}
        pages = []
        for path, stamp in files.items():
            if self._files is not None and self._files.get(path) == stamp:
                # An unchanged file can be absent because it is a draft.
                if path in previous:
                    pages.append(previous[path])
                continue
            page = parse_file(path, root)
            if self._include_drafts or not page.metadata.draft:
                pages.append(page)
        updated = DocsCollection(tuple(pages))
        return updated.merge(self.autodoc) if self.autodoc is not None else updated


class DocsPlugin:
    """Serve markdown documentation as first-class Chirp pages.

    Debug builds with Markdown in ``reload_include`` refresh changed files on
    the next docs request. Production uses the immutable startup collection.

    Args:
        content_dir: Path to the directory containing ``.md`` files.
        title: Title shown on the docs index page.
        include_drafts: If ``True``, draft pages are included.
        autodoc: If ``True`` (default), generate API reference from
            the frozen app state after freeze.
        tools: If ``True`` (default), register MCP tools for AI agent
            access.
        suspense: If ``True``, doc pages use Suspense rendering — the
            shell renders immediately, content streams in via OOB swap.
    """

    __slots__ = (
        "_autodoc",
        "_content_dir",
        "_include_drafts",
        "_suspense",
        "_title",
        "_tools",
    )

    def __init__(
        self,
        content_dir: str | Path,
        *,
        title: str = "Documentation",
        include_drafts: bool = False,
        autodoc: bool = True,
        tools: bool = True,
        suspense: bool = False,
    ) -> None:
        self._content_dir = Path(content_dir)
        self._title = title
        self._include_drafts = include_drafts
        self._autodoc = autodoc
        self._tools = tools
        self._suspense = suspense

    def register(self, app: App, prefix: str) -> None:
        """Wire routes, templates, filters, and globals into the app."""

        def reload_root() -> Path | None:
            # The dev CLI can bind debug config after plugins are mounted.
            if app.config.debug and ".md" in app.config.reload_include:
                return self._content_dir
            return None

        holder = _CollectionHolder(
            DocsCollection(())
            if reload_root() is not None
            else DocsCollection.load(self._content_dir, include_drafts=self._include_drafts),
            reload_root=reload_root,
            include_drafts=self._include_drafts,
        )
        holder.snapshot()
        title = self._title

        # Register template loader for default docs templates
        app.add_loader(PackageLoader("chirp.docs", "templates"))

        # Register markdown filter (idempotent — safe to call multiple times)
        register_markdown_filter(app)

        # Template globals read the last published snapshot without filesystem I/O.
        # docs_nav_items — callable, usable from any template in the app
        app.template_global("docs_nav_items")(lambda: holder.collection.as_nav())
        # docs_nav — alias, same callable
        app.template_global("docs_nav")(lambda: holder.collection.as_nav())

        # -- Contract checks --
        from chirp.docs.checks import (
            check_docs_cross_references,
            check_docs_no_drafts_exposed,
            check_docs_no_duplicate_slugs,
            check_docs_parseable,
        )

        normalized_prefix = "/" + prefix.strip("/")

        # Pass docs-specific data to checks via extras.
        # The holder is passed so checks see the live collection
        # (including autodoc pages merged at startup).
        app.set_contract_check_data("docs_content_dir", self._content_dir)
        app.set_contract_check_data("docs_prefix", normalized_prefix)
        app.set_contract_check_data("docs_include_drafts", self._include_drafts)
        app.set_contract_check_data("docs_holder", holder)

        app.register_contract_check(check_docs_parseable)
        app.register_contract_check(check_docs_no_duplicate_slugs)
        app.register_contract_check(check_docs_cross_references)
        app.register_contract_check(check_docs_no_drafts_exposed)

        # -- Autodoc startup hook --
        if self._autodoc:

            @app.on_startup
            def _merge_autodoc() -> None:
                from chirp.docs.autodoc import generate_autodoc

                autodoc_pages = generate_autodoc(app)
                if autodoc_pages:
                    autodoc_collection = DocsCollection(autodoc_pages)
                    holder.merge_autodoc(autodoc_collection)

        # -- MCP tools --
        if self._tools:
            from chirp.docs.tools import make_get_doc, make_list_docs, make_search_docs

            app.tool("search_docs", description="Search documentation by keyword")(
                make_search_docs(holder)
            )
            app.tool("get_doc", description="Retrieve a documentation page by slug")(
                make_get_doc(holder)
            )
            app.tool("list_docs", description="List documentation pages")(make_list_docs(holder))

        # -- Routes --

        # Production index and page handlers only read the in-memory collection.
        # Keep those on the loop and leave full-text scans on a worker.
        use_suspense = self._suspense

        @app.route(f"{normalized_prefix}/")
        async def docs_index():
            from chirp.freeze import SearchEntry, collecting_search_entries, search_contribute

            if collecting_search_entries():
                search_contribute(
                    SearchEntry(
                        url=f"{normalized_prefix}/",
                        title=title,
                        template_name=f"{_TEMPLATE_NS}/doc_list.html",
                    )
                )
            return Template(
                f"{_TEMPLATE_NS}/doc_list.html",
                docs_title=title,
                docs_nav_items=(await holder.page_snapshot()).as_nav(),
                docs_prefix=normalized_prefix,
            )

        app.freeze_exclude(f"{normalized_prefix}/search")

        @app.route(f"{normalized_prefix}/search")
        def docs_search(request):
            q = (request.query.get("q") or "").strip()
            results = holder.search(q) if q else ()
            return Fragment(
                f"{_TEMPLATE_NS}/doc_search_results.html",
                "doc_search_results",
                results=results,
                query=q,
                docs_prefix=normalized_prefix,
            )

        @app.freeze_params(f"{normalized_prefix}/{{slug:path}}")
        def _docs_freeze_params():
            return [{"slug": p.slug} for p in holder.snapshot().list()]

        @app.route(f"{normalized_prefix}/{{slug:path}}")
        async def docs_page(slug: str, request):
            collection = await holder.page_snapshot()
            doc = collection.get(slug)
            if doc is None:
                from chirp.errors import NotFound

                raise NotFound()

            from chirp.freeze import (
                BlockEntry,
                SearchEntry,
                collecting_search_entries,
                search_contribute,
            )

            if collecting_search_entries():
                block_entries = tuple(
                    BlockEntry(
                        block_id=b.id,
                        heading=b.heading,
                        body=_block_body_text(b.html),
                        anchor=b.anchor,
                        depth=b.depth,
                    )
                    for b in doc.blocks
                )
                search_contribute(
                    SearchEntry(
                        url=f"{normalized_prefix}/{slug}",
                        title=doc.title,
                        description=doc.metadata.description,
                        category=doc.metadata.category,
                        tags=doc.metadata.tags,
                        toc=tuple({"level": e.level, "id": e.id, "text": e.text} for e in doc.toc),
                        template_name=f"{_TEMPLATE_NS}/doc_page.html",
                        body=doc.raw[:500],
                        blocks=block_entries,
                    )
                )

            # Only the built-in navigation target needs the wider article,
            # table of contents and out-of-band sidebar. Keep other swaps narrow.
            if request.is_narrow_fragment and request.htmx_target_id == "doc_list":
                template = f"{_TEMPLATE_NS}/doc_page.html"
                return (
                    OOB(
                        Fragment(template, "doc_view", doc=doc, navigating=True),
                        Fragment(
                            template,
                            "doc_navigation",
                            docs_prefix=normalized_prefix,
                            docs_nav_items=collection.as_nav(),
                            active_slug=slug,
                        ),
                    ),
                    200,
                    {"Vary": "HX-Request, HX-Request-Type, HX-Target, HX-History-Restore-Request"},
                )

            if use_suspense:

                async def _load_doc():
                    return doc

                return Suspense(
                    f"{_TEMPLATE_NS}/doc_page.html",
                    defer_blocks=("doc_content", "doc_toc"),
                    doc=_load_doc(),
                    doc_title=doc.title,
                    docs_nav_items=collection.as_nav(),
                    active_slug=slug,
                    docs_prefix=normalized_prefix,
                )

            page = Page(
                f"{_TEMPLATE_NS}/doc_page.html",
                "doc_content",
                doc=doc,
                docs_nav_items=collection.as_nav(),
                active_slug=slug,
                docs_prefix=normalized_prefix,
            )
            return page, 200, {"Vary": "HX-Target, HX-History-Restore-Request"}
