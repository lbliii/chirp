"""Differential and delivery checks for the opt-in SQLite projection pilot."""

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, contextmanager
from dataclasses import dataclass, field, replace
from hashlib import shake_256
from threading import Barrier, Event
from unittest.mock import AsyncMock

import pytest
from kida import DictLoader, Environment

from chirp.data import Database, QueryError, Shape, shape
from chirp.data._burrow import Burrow, RowBlock, Window
from chirp.pages.reactive import BlockRef, DependencyIndex

WINDOW = Window("posts", "tenant_id", "board_id", ("id", "title"), 3, "visible")
DDL = """CREATE TABLE posts (
    id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, board_id INTEGER NOT NULL,
    title TEXT COLLATE NOCASE, body TEXT, visible INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX feed ON posts(tenant_id,board_id,visible,id DESC);
INSERT INTO posts(id,tenant_id,board_id,title) VALUES
    (1,1,1,'one'), (2,1,1,'two'), (3,1,1,'three'), (4,1,1,'four'), (5,2,1,'private');
"""


@shape(WINDOW.sql, scope=WINDOW.tenant)
@dataclass(frozen=True, slots=True)
class BurrowPost:
    id: int
    title: str | None = field(compare=False)


@pytest.fixture
async def db(tmp_path):
    db = Database(f"sqlite:///{tmp_path / 'feed.db'}")
    try:
        await db.execute_script(DDL + WINDOW.migration())
        yield db
    finally:
        await db.disconnect()


async def opened(db, tenant=1, part=1):
    return await Burrow.open(db, WINDOW, BurrowPost, tenant=tenant, partition=part)


async def check(db, watch, tenant=1, part=1):
    snapshot = await watch.refresh()
    actual = [(r.id, r.title) for r in snapshot.rows]
    expected = await Shape.fetch(BurrowPost, db, scope=tenant, partition=part)
    assert actual == [(r.id, r.title) for r in expected]
    return snapshot.decision


async def test_decisions(db):
    watch = await opened(db)
    assert await check(db, watch) == "initial"
    for sql, decision in (
        ("UPDATE posts SET body='edited' WHERE id=4", "clean"),
        ("UPDATE posts SET title=title WHERE id=4", "clean"),
        ("UPDATE posts SET title='private edit' WHERE id=5", "clean"),
        ("UPDATE posts SET title='old' WHERE id=1", "below-limit"),
        ("UPDATE posts SET title='FOUR' WHERE id=4", "changed"),
        ("UPDATE posts SET title=NULL WHERE id=3", "changed"),
        ("UPDATE posts SET visible=0 WHERE id=4", "changed"),
        ("UPDATE posts SET title='hidden' WHERE id=4", "clean"),
        ("UPDATE posts SET visible=1 WHERE id=4", "changed"),
        ("UPDATE posts SET id=8 WHERE id=1", "changed"),
        ("UPDATE posts SET id=1 WHERE id=8", "changed"),
        ("DELETE FROM posts WHERE id=2", "changed"),
        ("DELETE FROM posts", "changed"),
        ("INSERT INTO posts VALUES(10,1,1,'new','text',1)", "changed"),
    ):
        await db.execute(sql)
        assert await check(db, watch) == decision
    async with db.transaction():
        await db.execute("UPDATE posts SET title='intermediate'")
        await db.execute("UPDATE posts SET title='new'")
    assert await check(db, watch) == "equal"


async def test_external_commit_rollbacks_and_moves(tmp_path, db):
    a, b, c = await opened(db), await opened(db, 2), await opened(db, 1, 2)
    for w in (a, b, c):
        await w.refresh()
    with closing(sqlite3.connect(tmp_path / "feed.db")) as other:
        other.execute("UPDATE posts SET tenant_id=2 WHERE id=4")
        assert (await a.refresh()).decision == "clean"
        other.rollback()
        assert (await a.refresh()).decision == "clean"
        other.execute("UPDATE posts SET tenant_id=2 WHERE id=4")
        other.commit()
        assert await check(db, a) == "changed"
        assert await check(db, b, 2) == "changed"
        other.execute("INSERT OR REPLACE INTO posts VALUES (4,1,2,'moved','',1)")
        other.commit()
        assert await check(db, b, 2) == "changed"
        assert await check(db, c, 1, 2) == "changed"
        other.execute("UPDATE OR REPLACE posts SET id=4 WHERE id=5")
        other.commit()
        assert await check(db, c, 1, 2) == "changed"
        assert await check(db, b, 2) == "changed"
    async with db.transaction():
        with pytest.raises(RuntimeError, match="outside"):
            await a.refresh()
    assert (await (await opened(db)).refresh()).decision == "initial"


async def test_differential(db):
    samples = iter(shake_256(b"burrow moves").digest(4096))
    watches = [(t, p, await opened(db, t, p)) for t in (1, 2) for p in (1, 2)]
    for _ in range(80):
        async with db.transaction():
            for _ in range(1 + next(samples) % 4):
                key, tenant, board, flag = (
                    next(samples) % 20,
                    1 + next(samples) % 2,
                    1 + next(samples) % 2,
                    next(samples) % 2,
                )
                if next(samples) % 3 == 0:
                    await db.execute("DELETE FROM posts WHERE id=?", key)
                else:
                    await db.execute(
                        "INSERT OR REPLACE INTO posts VALUES(?,?,?,?,?,?)",
                        key,
                        tenant,
                        board,
                        str(next(samples)),
                        "",
                        flag,
                    )
        for t, p, w in watches:
            await check(db, w, t, p)


async def test_no_publish_on_failure_and_shared_checks(db, monkeypatch, tmp_path):
    watch = await opened(db)
    first = await watch.refresh()
    await db.execute("UPDATE posts SET title='next' WHERE id=4")
    with monkeypatch.context() as m:

        def fail(_conn):
            raise sqlite3.OperationalError("load failed")

        m.setattr(watch, "_probe", fail)
        with pytest.raises(QueryError, match="load failed"):
            await watch.refresh()
    assert (await watch.refresh()).rows is not first.rows
    # Commit from a second connection immediately after the version read.
    # The concurrent write must not leak into the current WAL snapshot.
    original = Database._log_query
    calls = 0

    def interleave(self, sql, params, elapsed):
        nonlocal calls
        if sql.startswith("SELECT revision"):
            calls += 1
            if calls == 1:
                with closing(sqlite3.connect(tmp_path / "feed.db", autocommit=True)) as other:
                    other.execute("UPDATE posts SET title='later' WHERE id=4")
        original(self, sql, params, elapsed)

    monkeypatch.setattr(Database, "_log_query", interleave)
    await db.execute("UPDATE posts SET title='earlier' WHERE id=4")
    a, b = await asyncio.gather(watch.refresh(), watch.refresh())
    assert [a.rows[0].title, b.rows[0].title] == ["earlier", "later"]
    assert (await watch.refresh(max_age=1)).decision == "shared"
    assert calls == 2


async def test_stream_delivery_and_revocation(db):
    env = Environment(
        loader=DictLoader(
            {
                "feed.html": "{% block titles %}{% for p in posts %}<b>{{ p.title }}</b>{% end %}{% end %}"
                "{% block banner %}{{ other }}{% end %}"
            }
        )
    )
    index = DependencyIndex()
    index.register_template(env, "feed.html")
    watch = await opened(db)
    auth = AsyncMock(return_value=True)

    def connect():
        return watch.stream(index, "posts", authorize=auth, interval=0.001).generator

    async with asyncio.timeout(3):
        fast, slow = connect(), connect()
        a, b = await anext(fast), await anext(slow)
        assert a.context["posts"] is b.context["posts"]
        assert a.target == "titles"
        await db.execute("UPDATE posts SET body='changed'")
        pending = asyncio.create_task(anext(fast))
        await asyncio.sleep(0.015)
        await db.execute("UPDATE posts SET title='<new>' WHERE id=4")
        fragment = await pending
        template = env.get_template(fragment.template_name)
        assert (
            template.render_block(fragment.block_name, **fragment.context)
            == "<b>&lt;new&gt;</b><b>three</b><b>two</b>"
        )
        await db.execute("UPDATE posts SET title='latest' WHERE id=4")
        assert (await anext(slow)).context["posts"][0].title == "latest"
        auth.return_value = False
        assert (await anext(fast)).context["posts"] == ()
        with pytest.raises(StopAsyncIteration):
            await anext(fast)
        await slow.aclose()
        auth.assert_awaited_with(1, 1)
        auth.side_effect = [True, False]
        assert (await anext(connect())).context["posts"] == ()
    with pytest.raises(ValueError, match="registered block"):
        watch.stream(index, "missing", authorize=auth)
    with pytest.raises(ValueError, match="interval"):
        watch.stream(index, "posts", authorize=auth, interval=0)


async def test_fail_closed(db):
    for kwargs in (
        {"table": "posts; drop table posts"},
        {"partition": "tenant_id"},
        {"limit": 0},
        {"columns": ("title",)},
    ):
        with pytest.raises(ValueError, match=r"Window|identifier"):
            replace(WINDOW, **kwargs)
    with pytest.raises(ValueError, match="flat Shape"):
        await Burrow.open(db, replace(WINDOW, limit=4), BurrowPost, tenant=1, partition=1)
    with pytest.raises(TypeError, match="integers"):
        await opened(db, True)
    await db.execute("CREATE UNIQUE INDEX extra ON posts(title)")
    with pytest.raises(ValueError, match="only unique"):
        await opened(db)
    await db.execute("DROP INDEX extra")
    await db.execute("DROP TRIGGER " + WINDOW._versions + "_delete")
    with pytest.raises(ValueError, match="stale"):
        await opened(db)


async def test_free_threaded_loops_share_file_only(tmp_path, db):
    main = await opened(db)
    barrier = Barrier(3, timeout=5)

    async def worker(tenant):
        local = Database(f"sqlite:///{tmp_path / 'feed.db'}", pool_size=1)
        try:
            with pytest.raises(RuntimeError, match="owning loop"):
                await main.refresh()
            watch = await opened(local, tenant)
            await watch.refresh()
            barrier.wait()
            await local.execute("UPDATE posts SET title=? WHERE tenant_id=?", str(tenant), tenant)
            barrier.wait()
            return [r.title for r in (await watch.refresh()).rows]
        finally:
            await local.disconnect()

    with ThreadPoolExecutor(3) as pool:
        outputs = list(pool.map(lambda t: asyncio.run(worker(t)), (1, 2, 3)))
    assert outputs == [["1", "1", "1"], ["2"], []]
    assert await check(db, main) == "initial"


async def test_chirp_event_stream(db, tmp_path):
    from chirp import App, AppConfig
    from chirp.testing import TestClient

    (tmp_path / "feed.html").write_text(
        "{% block titles %}<ol>{% for p in posts %}<li>{{ p.title }}</li>{% end %}</ol>{% end %}"
    )
    app = App(AppConfig(template_dir=str(tmp_path)))
    index = DependencyIndex()
    index.register("posts", BlockRef("feed.html", "titles"))
    watch = await opened(db)
    allowed = AsyncMock(side_effect=[True, True, False])

    @app.route("/live")
    async def live():
        return watch.stream(index, "posts", authorize=allowed, interval=0.001)

    async with TestClient(app) as client:
        result = await client.sse("/live", max_events=2, disconnect_after=2)
    assert result.status == 200
    assert len(result.events) == 2
    assert "<li>four</li><li>three</li><li>two</li>" in result.events[0].data
    assert "<ol></ol>" in result.events[1].data
    assert "private" not in result.events[0].data


async def test_cancel_during_read_cannot_rollback_the_next_writer(tmp_path, monkeypatch):
    async with Database(f"sqlite:///{tmp_path / 'cancel.db'}", pool_size=1) as db:
        await db.execute_script(DDL + WINDOW.migration())
        watch = await opened(db)
        entered = Event()
        release = Event()
        original = watch._probe

        def blocked(conn):
            entered.set()
            assert release.wait(timeout=5)
            return original(conn)

        monkeypatch.setattr(watch, "_probe", blocked)
        read = asyncio.create_task(watch.refresh())
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            read.cancel()
            await asyncio.sleep(0)
            read.cancel()
            write = asyncio.create_task(db.execute("UPDATE posts SET title='saved' WHERE id=4"))
            await asyncio.sleep(0.02)
            assert not write.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await read
        assert await write == 1
        assert (await watch.refresh()).rows[0].title == "saved"


async def test_burst_bound_cannot_hide_earlier_visible_change(db):
    watch = await opened(db)
    await watch.refresh()
    async with db.transaction():
        await db.execute("INSERT INTO posts VALUES(-3,1,1,'below','',1)")
        await db.execute("INSERT INTO posts VALUES(-2,1,1,'below','',1)")
        await db.execute("UPDATE posts SET title='old' WHERE id=1")
    assert await check(db, watch) == "below-limit"
    async with db.transaction():
        await db.execute("UPDATE posts SET title='new' WHERE id=4")
        await db.execute("UPDATE posts SET title='older' WHERE id=-3")
    assert await check(db, watch) == "changed"


async def test_mapped_id_cannot_change_the_sql_cutoff(db):
    @shape(WINDOW.sql, scope=WINDOW.tenant)
    @dataclass(frozen=True, slots=True)
    class MappedBurrowPost:
        id: int
        title: str

        def __post_init__(self):
            object.__setattr__(self, "id", self.id + 100)

    watch = await Burrow.open(db, WINDOW, MappedBurrowPost, tenant=1, partition=1)
    snapshot = await watch.refresh()
    assert snapshot.cutoff == 2
    assert snapshot.rows[-1].id == 102
    assert not snapshot.addressable
    await db.execute("UPDATE posts SET title='changed' WHERE id=3")
    assert (await watch.refresh()).rows[1].title == "changed"
    gen = row_stream(watch)
    await anext(gen)
    await db.execute("UPDATE posts SET title='second' WHERE id=3")
    watch.notify()
    async with asyncio.timeout(3):
        assert (await anext(gen)).target == "titles"
    await gen.aclose()


async def test_single_edit_reuses_unchanged_rows_and_keeps_tenant_scope(db):
    watch = await opened(db)
    before = await watch.refresh()
    await db.execute("UPDATE posts SET title='new' WHERE id=3")
    after = await watch.refresh()
    assert after.rows[0] is before.rows[0]
    assert after.rows[2] is before.rows[2]
    assert after.rows[1].title == "new"
    assert after.rows[1] is not before.rows[1]
    await db.execute("UPDATE posts SET tenant_id=2 WHERE id=3")
    assert await check(db, watch) == "changed"
    await db.execute("UPDATE posts SET title='hidden' WHERE id=3")
    assert await check(db, watch) == "clean"


async def test_signed_zero_preserves_rendered_value(db):
    @shape(WINDOW.sql, scope=WINDOW.tenant)
    @dataclass(frozen=True, slots=True)
    class BurrowFloat:
        id: int
        title: float

    await db.execute("UPDATE posts SET title='0.0'")
    watch = await Burrow.open(db, WINDOW, BurrowFloat, tenant=1, partition=1)
    assert str((await watch.refresh()).rows[0].title) == "0.0"
    await db.execute("UPDATE posts SET title='-0.0' WHERE id=4")
    assert str((await watch.refresh()).rows[0].title) == "-0.0"


ROW_TEMPLATE = (
    "{% def cell(post) %}<b>{{ post.title }}</b>{% end %}"
    '<div id="titles">{% block titles %}<ol>{% for post in posts %}'
    '<li id="p-{{ post.id }}">{{ cell(post) }}</li>{% end %}</ol>{% end %}</div>'
    "{% if post is defined %}{% block line %}{{ cell(post) }}{% end %}{% end %}"
)


def row_stream(watch, *, maximum=16, block="line", auth=None, row=None):
    index = DependencyIndex()
    index.register("posts", BlockRef("feed.html", "titles"))
    return watch.stream(
        index,
        "posts",
        authorize=auth or AsyncMock(return_value=True),
        interval=60,
        row=row or RowBlock(block, "post", "p-", max_rows=maximum),
    ).generator


@pytest.mark.parametrize(
    ("dialect", "maximum", "block"),
    [
        ("partial", 16, "line"),
        ("partial", 1, "line"),
        (None, 16, "line"),
        ("partial", 16, "missing"),
    ],
)
async def test_row_stream_wire_and_fallbacks(db, dialect, maximum, block):
    from chirp import App, AppConfig, EventStream
    from chirp.testing import TestClient

    template = ROW_TEMPLATE.replace("post.title", "counted(post)")
    app = App(AppConfig(htmx=True, extra_loaders=(DictLoader({"feed.html": template}),)))
    rendered = []

    @app.template_global("counted")
    def counted(post):
        rendered.append(post.id)
        return post.title

    watch = await opened(db)

    @app.route("/live")
    async def live():
        async def updates():
            gen = row_stream(watch, maximum=maximum, block=block)
            try:
                yield await anext(gen)
                for sql in (
                    "UPDATE posts SET title='<new>' WHERE id=3",
                    "UPDATE posts SET title='pair' WHERE id IN (3,4)",
                    "DELETE FROM posts WHERE id=3",
                ):
                    await db.execute(sql)
                    watch.notify()
                    yield await anext(gen)
            finally:
                await gen.aclose()

        return EventStream(updates())

    async with TestClient(app) as client:
        result = await client.sse("/live", request_type=dialect, max_events=4, disconnect_after=3)
    first, one, pair, removed = result.events
    assert '<li id="p-4"><b>four</b></li>' in first.data
    assert "private" not in first.data
    assert "&lt;new&gt;" in one.data
    assert '<li id="p-1">' in removed.data
    assert 'id="p-3"' not in removed.data
    if dialect and block == "line":
        assert (
            one.data
            == '<hx-partial hx-target="#p-3" hx-swap="innerHTML"><b>&lt;new&gt;</b></hx-partial>'
        )
        assert rendered == [4, 3, 2, 3, 4, 3, *([] if maximum >= 2 else [2]), 4, 2, 1]
        if maximum >= 2:
            assert pair.data.count("<hx-partial ") == 2
            assert 'hx-target="#p-3"' in pair.data
            assert 'hx-target="#p-4"' in pair.data
            assert "two" not in pair.data
        else:
            assert "<ol>" in pair.data
            assert "two" in pair.data
    else:
        assert "<ol>" in one.data
        assert "two" in pair.data
    if not dialect:
        assert all(event.event == "titles" for event in result.events)


async def test_each_reader_diffs_from_its_own_snapshot(db):
    watch = await opened(db)
    fast, slow = row_stream(watch), row_stream(watch)
    async with asyncio.timeout(3):
        await anext(fast)
        await anext(slow)
        for key in (3, 4):
            await db.execute("UPDATE posts SET title='edit' WHERE id=?", key)
            watch.notify()
            assert [e.target for e in (await anext(fast)).edits] == [f"p-{key}"]
        assert [e.target for e in (await anext(slow)).edits] == ["p-4", "p-3"]
        await fast.aclose()
        await slow.aclose()
        fresh = row_stream(watch)
        assert (await anext(fresh)).target == "titles"
        await fresh.aclose()


async def test_notify_after_commit_only_and_deny_before_row_delivery(db):
    watch = await opened(db)
    auth = AsyncMock(side_effect=[True, True, True, False])
    gen = row_stream(watch, auth=auth)
    await anext(gen)
    async with db.transaction():
        await db.execute("UPDATE posts SET title='secret' WHERE id=4")
        with pytest.raises(RuntimeError, match="after commit"):
            watch.notify()
    watch.notify()
    async with asyncio.timeout(3):
        cleared = await anext(gen)
        assert cleared.target == "titles"
        assert cleared.context == {"posts": ()}
        with pytest.raises(StopAsyncIteration):
            await anext(gen)


@pytest.mark.parametrize(
    "args", [("line", "post", "#bad"), ("line", "target", "p-"), ("line", "post", "p-", 0)]
)
def test_row_contract(args):
    with pytest.raises(ValueError, match=r"Expected|budget"):
        RowBlock(*args)


async def test_lost_render_requires_snapshot_before_patches(db):
    from chirp import App, AppConfig, EventStream
    from chirp.testing import TestClient

    template = ROW_TEMPLATE.replace("post.title", "flaky(post)")
    app = App(AppConfig(htmx=True, extra_loaders=(DictLoader({"feed.html": template}),)))
    watch = await opened(db)

    @app.template_global("flaky")
    def flaky(post):
        if post.title == "broken":
            raise ValueError("Cannot render this version")
        return post.title

    @app.route("/live")
    async def live():
        async def updates():
            gen = row_stream(watch)
            try:
                yield await anext(gen)
                for key, title in ((3, "broken"), (3, "recovered"), (2, "next")):
                    await db.execute("UPDATE posts SET title=? WHERE id=?", title, key)
                    watch.notify()
                    yield await anext(gen)
            finally:
                await gen.aclose()

        return EventStream(updates())

    async with TestClient(app) as client:
        result = await client.sse("/live", request_type="partial", max_events=4, disconnect_after=3)
    _, error, recovered, next_edit = result.events
    assert error.event == "error"
    assert 'hx-target="#titles"' in recovered.data
    assert "<b>recovered</b>" in recovered.data
    assert 'hx-target="#p-2"' in next_edit.data


async def test_reader_can_skip_a_reverted_edit(db):
    watch = await opened(db)
    gen = row_stream(watch)
    await anext(gen)
    for title in ("changed", "three"):
        await db.execute("UPDATE posts SET title=? WHERE id=3", title)
        watch.notify()
        await watch.refresh()
    # The other reader published two snapshots. Neither change needs to go out.
    pending = asyncio.create_task(anext(gen))
    async with asyncio.timeout(3):
        await asyncio.sleep(0)
        await db.execute("UPDATE posts SET title='last' WHERE id=4")
        watch.notify()
        delta = await pending
        assert [edit.target for edit in delta.edits] == ["p-4"]
    await gen.aclose()


def shared_rows(watch, source=ROW_TEMPLATE, maximum=16, *, transport=None):
    return watch.share_rows(
        RowBlock("line", "post", "p-", max_rows=maximum),
        template_name="feed.html",
        source=source,
        delivery="direct",
        transport=transport,
    )


async def test_shared_html_never_shares_access_or_ambient_context(db, monkeypatch):
    from contextvars import ContextVar

    from chirp import App, AppConfig, EventStream
    from chirp.testing import TestClient

    watch = await opened(db)
    shared = shared_rows(watch)
    viewer = ContextVar("viewer", default="absent")
    renders = []
    original = shared._render_cell
    ready = asyncio.Barrier(4)
    warm = asyncio.Event()

    def counted(item):
        renders.append((item.id, viewer.get()))
        html = original(item)
        warm.set()
        return html

    monkeypatch.setattr(shared, "_render_cell", counted)
    app = App(AppConfig(htmx=True, extra_loaders=(DictLoader({"feed.html": ROW_TEMPLATE}),)))

    @app.route("/live/{user}")
    async def live(user: str):
        checks = 0

        async def allowed(tenant, board):
            nonlocal checks
            assert (tenant, board) == (1, 1)
            checks += 1
            if user == "revoked" and checks == 4:
                # The cache is hot before this reader loses access.
                await warm.wait()
                return False
            return True

        async def events():
            gen = row_stream(watch, row=shared, auth=allowed)
            try:
                yield await anext(gen)
                await ready.wait()
                if user == "first":
                    await db.execute("UPDATE posts SET title='<safe>' WHERE id=3")
                    watch.notify()
                viewer.set(user)
                yield await anext(gen)
            finally:
                await gen.aclose()

        return EventStream(events())

    async with TestClient(app) as client, asyncio.timeout(8):
        first, second, revoked, legacy = await asyncio.gather(
            *(
                client.sse(
                    f"/live/{name}",
                    request_type=None if name == "legacy" else "partial",
                    max_events=2,
                    disconnect_after=5,
                )
                for name in ("first", "second", "revoked", "legacy")
            )
        )
    assert first.events[1].data == second.events[1].data
    assert 'hx-target="#p-3"' in first.events[1].data
    assert "&lt;safe&gt;" in first.events[1].data
    assert renders == [(3, "absent")]
    assert "<ol></ol>" in revoked.events[1].data
    assert "safe" not in revoked.events[1].data
    assert legacy.events[1].event == "titles"
    assert "<ol>" in legacy.events[1].data


async def test_shared_rows_partition_template_and_presentation_isolation(db):
    watch = await opened(db)
    shared = shared_rows(watch)
    with pytest.raises(ValueError, match="different watch"):
        row_stream(await opened(db, tenant=2), row=shared)
    with pytest.raises(ValueError, match="different watch"):
        row_stream(await opened(db), row=shared)
    with pytest.raises(ValueError, match="different watch or template"):
        row_stream(
            watch,
            row=watch.share_rows(
                RowBlock("line", "post", "p-"), template_name="unrelated.html", source=ROW_TEMPLATE
            ),
        )
    with pytest.raises(ValueError, match="Missing shared"):
        shared_rows(watch, "<b>No block here</b>")
    other = shared_rows(watch, ROW_TEMPLATE.replace("<b>", "<b>Other "))
    a, b = row_stream(watch, row=shared), row_stream(watch, row=other)
    async with asyncio.timeout(3):
        await anext(a)
        await anext(b)
        await db.execute("UPDATE posts SET title='first' WHERE id=3")
        watch.notify()
        left, right = await anext(a), await anext(b)
        assert left.render(left.edits[0]) == "<b>first</b>"
        assert right.render(right.edits[0]) == "<b>Other first</b>"
        await a.aclose()
        await b.aclose()


async def test_delayed_reader_cannot_replace_newer_html_or_expand_cache(db, monkeypatch):
    watch = await opened(db)
    shared = shared_rows(watch, maximum=2)
    rendered = []
    original = shared._render_cell

    def counted(item):
        rendered.append(item.title)
        return original(item)

    monkeypatch.setattr(shared, "_render_cell", counted)
    fast, slow = row_stream(watch, row=shared), row_stream(watch, row=shared)
    async with asyncio.timeout(3):
        await anext(fast)
        await anext(slow)
        await db.execute("UPDATE posts SET title='old' WHERE id=3")
        watch.notify()
        old = await anext(fast)
        await db.execute("UPDATE posts SET title='new' WHERE id IN (3,4)")
        watch.notify()
        new = await anext(fast)
        assert [new.render(edit) for edit in new.edits] == ["<b>new</b>"] * 2
        assert old.render(old.edits[0]) == "<b>old</b>"
        delayed = await anext(slow)
        assert [delayed.render(edit) for edit in delayed.edits] == ["<b>new</b>"] * 2
        assert rendered == ["new", "new", "old"]
        assert len(shared._cells) == 2
        await fast.aclose()
        await slow.aclose()


async def test_shared_render_failure_uses_only_private_full_snapshot(db):
    from chirp import App, AppConfig, EventStream
    from chirp.testing import TestClient

    watch = await opened(db)
    source = ROW_TEMPLATE.replace("{{ post.title }}", "{{ private_label() }} {{ post.title }}")
    shared = shared_rows(watch, source)
    app = App(AppConfig(htmx=True, extra_loaders=(DictLoader({"feed.html": source}),)))
    app.template_global("private_label")(lambda: "viewer only")

    @app.route("/live")
    async def live():
        async def events():
            gen = row_stream(watch, row=shared)
            try:
                yield await anext(gen)
                await db.execute("UPDATE posts SET title='current' WHERE id=3")
                watch.notify()
                yield await anext(gen)
            finally:
                await gen.aclose()

        return EventStream(events())

    async with TestClient(app) as client:
        result = await client.sse("/live", request_type="partial", max_events=2, disconnect_after=3)
    assert 'hx-target="#titles"' in result.events[1].data
    assert "viewer only current" in result.events[1].data
    assert not shared._cells
    assert all(slot.body is None for slot in shared._frames.values())


async def test_poll_waiters_resume_after_first_reader_cancels(db, monkeypatch):
    watch = await opened(db)
    shared = shared_rows(watch)
    a, b, c = [row_stream(watch, row=shared) for _ in range(3)]
    async with asyncio.timeout(5):
        for reader in (a, b, c):
            await anext(reader)
        original = watch.refresh
        first = asyncio.Event()
        calls = 0

        async def paused(*, max_age):
            nonlocal calls
            calls += 1
            if calls == 1:
                first.set()
                await asyncio.Event().wait()
            return await original(max_age=max_age)

        monkeypatch.setattr(watch, "refresh", paused)
        await db.execute("UPDATE posts SET title='after' WHERE id=2")
        watch.notify()
        cancelled = asyncio.create_task(anext(a))
        await first.wait()
        remaining = [asyncio.create_task(anext(reader)) for reader in (b, c)]
        await asyncio.sleep(0)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        deltas = await asyncio.gather(*remaining)
        assert calls == 2
        assert all(d.render(d.edits[0]) == "<b>after</b>" for d in deltas)
        for reader in (a, b, c):
            await reader.aclose()


async def test_shared_block_matches_chirp_whitespace_and_escaping(db):
    from chirp.config import AppConfig
    from chirp.templating.integration import create_environment

    source = ROW_TEMPLATE.replace(
        "{{ post.title }}", "{% for word in post.title.split() %}\n  <i>{{ word }}</i>\n{% end %}"
    )
    env = create_environment(AppConfig(extra_loaders=(DictLoader({"feed.html": source}),)), {}, {})
    template = env.get_template("feed.html")
    watch = await opened(db)
    handle = shared_rows(watch, source)
    item = BurrowPost(3, "<tag> two")
    result = handle._render_cell(item)
    assert result == template.render_block("line", post=item)
    assert "&lt;tag&gt;" in result


async def test_shared_renderer_rejects_model_behavior_and_resets_context(db, monkeypatch):
    from contextvars import ContextVar

    watch = await opened(db)
    handle = shared_rows(watch)
    marker = ContextVar("marker", default="clear")
    render = handle._render_cell

    def checked(item):
        assert marker.get() == "clear"
        return render(item)

    monkeypatch.setattr(handle, "_render_cell", checked)
    gen = row_stream(watch, row=handle)
    await anext(gen)
    await db.execute("UPDATE posts SET title='plain' WHERE id=4")
    watch.notify()
    async with asyncio.timeout(3):
        delta = await anext(gen)
    token = marker.set("session")
    try:
        assert delta.render(delta.edits[0]) == "<b>plain</b>"
        assert marker.get() == "session"
    finally:
        marker.reset(token)
        await gen.aclose()

    class UnsafeText(str):
        def __html__(self):
            return "<em>raw</em>"

    with pytest.raises(TypeError, match="plain scalar"):
        render(BurrowPost(4, UnsafeText("text")))


@asynccontextmanager
async def delivery_client(
    watch, shared, *, auth=None, block=None, interval=60, heartbeat=15, drain=None, dialect="htmx4"
):
    from chirp.realtime.sse import handle_sse

    index = DependencyIndex()
    index.register("posts", BlockRef("feed.html", "titles"))
    stream = watch.stream(
        index,
        "posts",
        interval=interval,
        row=shared,
        authorize=auth or AsyncMock(return_value=True),
    )
    out = asyncio.Queue()
    disconnected = asyncio.Event()
    sending = False

    async def send(message):
        nonlocal sending
        assert not sending, "Concurrent writes to one client"
        body = message.get("body", b"")
        if not body:
            return
        sending = True
        try:
            out.put_nowait(body)
            if block is not None and b'hx-target="#p-' in body:
                await block.wait()
        finally:
            sending = False

    async def receive():
        await disconnected.wait()
        return {"type": "http.disconnect"}

    task = asyncio.create_task(
        handle_sse(
            replace(stream, heartbeat_interval=heartbeat),
            send,
            receive,
            kida_env=Environment(loader=DictLoader({"feed.html": ROW_TEMPLATE})),
            dialect=dialect,
            drain=drain,
        )
    )
    try:
        initial = await out.get()
        assert b"<ol>" in initial
        yield out, task
    finally:
        disconnected.set()
        await task


@pytest.mark.parametrize("dialect", ["htmx4", "legacy"])
async def test_transport_binds_only_during_managed_response_start(db, dialect):
    from chirp.realtime.sse import handle_sse

    watch = await opened(db)
    active = False
    seen = []

    @contextmanager
    def bind():
        nonlocal active
        active = True
        try:
            yield
        finally:
            active = False

    with pytest.raises(ValueError, match="direct delivery"):
        watch.share_rows(
            RowBlock("line", "post", "p-"),
            template_name="feed.html",
            source=ROW_TEMPLATE,
            transport=bind,
        )
    index = DependencyIndex()
    index.register("posts", BlockRef("feed.html", "titles"))
    stream = watch.stream(
        index,
        "posts",
        row=shared_rows(watch, transport=bind),
        authorize=AsyncMock(return_value=True),
    )
    done = asyncio.Event()

    async def send(message):
        seen.append((message["type"], active))
        if message.get("body"):
            done.set()

    async def receive():
        await done.wait()
        return {"type": "http.disconnect"}

    async with asyncio.timeout(5):
        await handle_sse(
            stream,
            send,
            receive,
            dialect=dialect,
            kida_env=Environment(loader=DictLoader({"feed.html": ROW_TEMPLATE})),
        )
    assert seen[0] == ("http.response.start", dialect == "htmx4")
    assert len(seen) > 1
    assert not active
    assert not any(bound for _, bound in seen[1:])


async def test_direct_delivery_shares_bytes_and_respects_each_reader_baseline(db):
    watch = await opened(db)
    shared = shared_rows(watch)
    gate = asyncio.Event()
    async with (
        asyncio.timeout(6),
        delivery_client(watch, shared) as (fast, _),
        delivery_client(watch, shared) as (peer, _),
        delivery_client(watch, shared, block=gate) as (slow, _),
        delivery_client(watch, shared, dialect="legacy") as (legacy, _),
    ):
        assert watch._groups[60].waiters == 3
        await db.execute("UPDATE posts SET title=? WHERE id=3", "café\r\n<&>")
        watch.notify()
        first = await fast.get()
        assert first is await peer.get()
        assert first is await slow.get()
        assert "café\ndata: &lt;&amp;&gt;".encode() in first
        assert (await legacy.get()).startswith(b"event: titles\n")
        # One slow socket cannot delay fast readers or take their newer slot.
        for key in (4, 2):
            await db.execute("UPDATE posts SET title='later' WHERE id=?", key)
            watch.notify()
            single = await fast.get()
            assert single is await peer.get()
            assert single.count(b"<hx-partial ") == 1
            assert f'hx-target="#p-{key}"'.encode() in single
        gate.set()
        catchup = await slow.get()
        assert catchup.count(b"<hx-partial ") == 2
        assert b'hx-target="#p-4"' in catchup
        assert b'hx-target="#p-2"' in catchup
        assert b'hx-target="#p-3"' not in catchup
        assert len(shared._frames) == 2
    assert not watch._groups


async def test_direct_heartbeat_does_not_cancel_authorization_or_prevent_drain(db):
    watch = await opened(db)
    shared = shared_rows(watch)
    drain = asyncio.get_running_loop().create_future()
    barrier = asyncio.Event()
    checks = 0

    async def authorize(tenant, board):
        nonlocal checks
        checks += 1
        if checks == 3:
            await barrier.wait()
        return True

    async with (
        asyncio.timeout(6),
        delivery_client(watch, shared, auth=authorize, heartbeat=1, drain=drain) as (client, task),
    ):
        await db.execute("UPDATE posts SET title='resumed' WHERE id=4")
        watch.notify()
        assert await client.get() == b": heartbeat\n\n"
        barrier.set()
        assert b"resumed" in await client.get()
        assert checks == 4
        drain.set_result("deploy")
        await task
    assert not watch._groups


async def test_direct_revocation_after_other_connection_publishes_frame(db):
    watch = await opened(db)
    shared = shared_rows(watch)
    release = asyncio.Event()
    calls = 0

    async def authorize(tenant, board):
        nonlocal calls
        calls += 1
        if calls == 4:
            await release.wait()
            return False
        return True

    async with (
        asyncio.timeout(4),
        delivery_client(watch, shared) as (allowed, _),
        delivery_client(watch, shared, auth=authorize) as (revoked, task),
    ):
        await db.execute("UPDATE posts SET title='private now' WHERE id=3")
        watch.notify()
        assert b"private now" in await allowed.get()
        release.set()
        denial = await revoked.get()
        assert b"<ol></ol>" in denial
        assert b"private now" not in denial
        await task
        assert revoked.empty()


async def test_group_poll_recovers_without_notification_and_cleans_up(db):
    watch = await opened(db)
    shared = shared_rows(watch)
    async with (
        asyncio.timeout(4),
        delivery_client(watch, shared, interval=0.05) as (first, _),
        delivery_client(watch, shared, interval=0.05) as (second, _),
    ):
        timer = watch._groups[0.05].timer
        await db.execute("UPDATE posts SET title='external' WHERE id=2")
        body = await first.get()
        assert b"external" in body
        assert body is await second.get()
    assert not watch._groups
    assert timer.cancelled()


async def test_shared_delivery_is_opt_in_and_frames_are_bounded(db):
    from chirp.realtime.events import DirectEventStream

    watch = await opened(db)
    row = RowBlock("line", "post", "p-", max_rows=2)
    original = watch.share_rows(row, template_name="feed.html", source=ROW_TEMPLATE)
    index = DependencyIndex()
    index.register("posts", BlockRef("feed.html", "titles"))
    stream = watch.stream(index, "posts", authorize=AsyncMock(return_value=True), row=original)
    assert not isinstance(stream, DirectEventStream)
    assert original._delivery == "html"
    with pytest.raises(ValueError, match="delivery mode"):
        watch.share_rows(row, template_name="feed.html", source=ROW_TEMPLATE, delivery="invalid")
    shared = shared_rows(watch, maximum=2)
    first = shared._frame(1, (0,))
    assert first is not None
    assert shared._frame(1, (0,)) is first
    assert shared._frame(1, (1, 2)) is None
    assert shared._frame(2, (1, 2)) is not None
    assert shared._frame(1, (0,)) is None
    assert len(shared._frames) == 1
    assert shared._frame_rows == 2
