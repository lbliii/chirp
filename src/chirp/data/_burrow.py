"""Burrow pilot. Explicit SQLite top-N Shapes, no changes to normal Database access."""

import asyncio
import contextlib
import hashlib
import re
import sqlite3
from bisect import bisect_left
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import Context
from dataclasses import dataclass, fields, replace
from functools import partial
from operator import neg
from time import monotonic
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

import anyio

from chirp.data._mapping import map_rows
from chirp.data._sqlite import AsyncConnection
from chirp.data.database import Database, _in_transaction
from chirp.data.errors import QueryError
from chirp.data.shapes import Shape, _bind_params, _compiled_statement, _meta

if TYPE_CHECKING:
    from chirp.pages.reactive import DependencyIndex
    from chirp.realtime.events import EventStream, FragmentDelta, SharedFrame
    from chirp.templating.returns import Fragment

type Transport = Callable[[], contextlib.AbstractContextManager[None]]
type Delivery = Literal["html", "frame", "direct"]
type Decision = Literal["initial", "clean", "below-limit", "equal", "changed", "shared"]


@dataclass(frozen=True, slots=True)
class Window:
    """One flat Shape, ordered by its integer primary key, newest first."""

    table: str
    tenant: str
    partition: str
    columns: tuple[str, ...]
    limit: int
    visible: str | None = None

    def __post_init__(self) -> None:
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError("The Window limit must be a positive integer.")
        if not isinstance(self.columns, tuple) or "id" not in self.columns:
            raise ValueError("Window columns must be a tuple including id.")
        names = (self.tenant, self.partition, *self.columns)
        if self.visible is not None:
            names += (self.visible,)
        if len(set(names)) != len(names):
            raise ValueError("Window fields must be distinct across scope and projected columns.")
        for name in (self.table, *names):
            if not re.fullmatch("[a-z_][a-z_0-9]*", name):
                raise ValueError(
                    f"Expected a lowercase SQL identifier for the window, got {name!r}."
                )

    @property
    def sql(self) -> str:
        """Use with @shape(window.sql, scope=window.tenant)."""
        return self._select(point=False)

    def _select(self, *, point: bool) -> str:
        where = f"{self.partition} = :partition"
        if point:
            where += " AND id = :item"
        if self.visible:
            where += f" AND {self.visible} = 1"
        return " ".join(
            (
                "SELECT",
                ", ".join(self.columns),
                "FROM",
                self.table,
                "WHERE",
                where,
                "ORDER BY id DESC LIMIT",
                str(self.limit),
            )
        )

    @property
    def _versions(self) -> str:
        signature = f"v3:{self.tenant}:{self.sql}"
        return "burrow_" + hashlib.sha256(signature.encode()).hexdigest()[:24]

    def migration(self) -> str:
        """Plain, reviewable SQLite DDL. Apply once in a migration before watching."""
        table = self._versions
        tenant, part = self.tenant, self.partition

        upsert = """ON CONFLICT(tenant, part) DO UPDATE SET
            run_base=CASE WHEN excluded.touched < touched THEN revision ELSE run_base END,
            revision=revision+1, touched=excluded.touched, patchable=excluded.patchable;"""

        def bump(side: str, condition: str, key: str, patch: str = "0") -> str:
            return f"""INSERT INTO {table}(tenant, part, revision, touched, patchable)
                SELECT {side}.{tenant}, {side}.{part}, 1, {key}, {patch} WHERE {condition}
                {upsert}"""

        old = f"OLD.{self.visible} = 1" if self.visible else "1"
        new = f"NEW.{self.visible} = 1" if self.visible else "1"
        moved = f"OLD.{tenant} IS NOT NEW.{tenant} OR OLD.{part} IS NOT NEW.{part}"
        changes = [moved]
        for field in self.columns:
            changes.append(f"OLD.{field} COLLATE BINARY IS NOT NEW.{field}")
            changes.append(f"typeof(OLD.{field}) <> typeof(NEW.{field})")
        if self.visible:
            changes.append(f"OLD.{self.visible} IS NOT NEW.{self.visible}")
        # If both sides remain visible in the same partition, bump once and
        # retain the higher id. A move or visibility transition touches both
        # *visible* endpoints, including rows previously outside the result.
        leave = f"({old}) AND (({moved}) OR ({new}) IS NOT TRUE)"
        patch = f"({old}) AND NOT ({moved}) AND OLD.id = NEW.id"
        # REPLACE may delete the displaced row without firing a delete trigger.
        # Cover primary-key collisions before INSERT and UPDATE, including moves.
        victim = f"AND {self.visible} = 1" if self.visible else ""
        displace = " ".join(
            (
                "INSERT INTO",
                table,
                "(tenant, part, revision, touched)",
                "SELECT",
                f"{tenant}, {part}, 1, id",
                "FROM",
                self.table,
                "WHERE id = NEW.id",
                victim,
                upsert,
            )
        )
        return f"""CREATE TABLE {table} (
            tenant INTEGER NOT NULL, part INTEGER NOT NULL,
            revision INTEGER NOT NULL, touched INTEGER NOT NULL, run_base INTEGER NOT NULL DEFAULT 0,
            patchable INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (tenant, part)
        ) WITHOUT ROWID;
        CREATE TRIGGER {table}_replace BEFORE INSERT ON {self.table} BEGIN
            {displace}
        END;
        CREATE TRIGGER {table}_rekey BEFORE UPDATE ON {self.table} WHEN OLD.id <> NEW.id BEGIN
            {displace}
        END;
        CREATE TRIGGER {table}_insert AFTER INSERT ON {self.table} WHEN {new} BEGIN
            {bump("NEW", "1", "NEW.id")}
        END;
        CREATE TRIGGER {table}_delete AFTER DELETE ON {self.table} WHEN {old} BEGIN
            {bump("OLD", "1", "OLD.id")}
        END;
        CREATE TRIGGER {table}_update AFTER UPDATE ON {self.table}
        WHEN {" OR ".join(changes)} BEGIN
            {bump("OLD", leave, "OLD.id")}
            {bump("NEW", new, "max(OLD.id, NEW.id)", patch)}
        END;"""

    async def validate(self, db: Database, model: type) -> None:
        """Check the plan against the deployed schema before accepting readers."""
        if db._driver != "sqlite" or _in_transaction():
            raise ValueError("Validate Burrow on a SQLite connection outside any transaction.")
        meta = _meta(model)
        Shape.validate(model)
        if (
            meta.sql != self.sql
            or meta.scope != self.tenant
            or meta.nested
            or meta.computed
            or tuple(f.name for f in fields(model)) != self.columns
        ):
            raise ValueError("Burrow needs a flat Shape matching the exact window and tenant.")
        info = await db.fetch_raw(f"PRAGMA table_info({self.table})")
        schema = {row["name"]: row for row in info}
        if [row["name"] for row in info if row["pk"]] != ["id"] or schema["id"][
            "type"
        ] != "INTEGER":
            raise ValueError("Burrow requires a table with an id INTEGER PRIMARY KEY.")
        indexes = await db.fetch_raw(f"PRAGMA index_list({self.table})")
        if any(row["unique"] for row in indexes):
            raise ValueError("Burrow requires id as the only unique key to track REPLACE.")
        if dict(model.__annotations__).get("id") not in (int, "int"):
            raise ValueError("Annotate the Window model's id field as an int.")
        required = {self.tenant, self.partition}
        if self.visible:
            required.add(self.visible)
        if not (required | set(self.columns)) <= schema.keys():
            raise ValueError("The Burrow window references columns missing from the SQLite table.")
        if any(
            schema[name]["type"] != "INTEGER" or not schema[name]["notnull"] for name in required
        ):
            raise ValueError("Burrow partition, tenant and visibility must be INTEGER NOT NULL.")
        definitions = await db.fetch_raw(
            "SELECT sql FROM sqlite_schema WHERE type='trigger' AND tbl_name=? AND name GLOB ?",
            self.table,
            self._versions + "_*",
        )
        expected = {
            "CREATE TRIGGER " + s.strip().removesuffix(";")
            for s in self.migration().split("CREATE TRIGGER ")[1:]
        }
        if {row["sql"] for row in definitions} != expected:
            raise ValueError("Missing or stale Burrow triggers. Check the window migration.")


@dataclass(frozen=True, slots=True)
class Snapshot[T]:
    rows: tuple[T, ...]
    revision: int
    decision: Decision
    cutoff: int | None
    ids: tuple[int, ...]
    # An application mapper can normalize IDs or even introduce collisions.
    addressable: bool
    # Valid for the immediately preceding revision only. It never retains
    # the previous tuple, so a slow client cannot build a history chain.
    patch_index: int | None = None


@dataclass(frozen=True, slots=True)
class RowBlock:
    """Opt in to independent, ID-addressed row interiors in one list block."""

    block: str
    item: str
    prefix: str
    max_rows: int = 16

    def __post_init__(self) -> None:
        if (
            not self.block.isidentifier()
            or not self.item.isidentifier()
            or self.item in {"target", "swap"}
        ):
            raise ValueError("Expected a named row block and a simple row variable.")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", self.prefix):
            raise ValueError("Expected a row ID prefix safe for CSS selectors.")
        if type(self.max_rows) is not int or self.max_rows < 1:
            raise ValueError("The row patch budget must be a positive integer.")


class SharedRows[T]:
    """An explicit, loop-local group for one trusted, viewer-independent Kida block.

    Build once per watch and presentation. Never cache the application
    environment, request, authorization result, full fragment or subscriber.
    """

    def __init__(
        self,
        watch: Burrow[T],
        row: RowBlock,
        template_name: str,
        source: str,
        delivery: Delivery,
        transport: Transport | None,
    ):
        if delivery not in ("html", "frame", "direct"):
            raise ValueError("Unknown shared row delivery mode. Choose html, frame or direct.")
        if transport is not None and (delivery != "direct" or not callable(transport)):
            raise ValueError("A transport binding requires direct delivery and a callable.")
        self._transport = transport
        self._delivery = delivery
        from kida import Environment

        self._owner = watch
        self._row = row
        self._name = template_name
        # Separate from Chirp's request-bound globals, filters and loaders.
        env = Environment(
            autoescape=True,
            strict_undefined=True,
            trim_blocks=True,
            lstrip_blocks=True,
            enable_htmx_helpers=False,
        )
        env.globals.pop("_", None)
        env.globals.pop("_n", None)
        self._template = Context().run(env.from_string, source, name=template_name)
        if row.block not in self._template.list_blocks():
            raise ValueError(f"Missing shared Kida block {row.block!r} in the supplied template.")
        self._revision = -1
        self._cells: dict[int, tuple[T, str]] = {}
        self._frames: dict[tuple[int, ...], SharedFrame] = {}
        self._frame_rows = 0

    def _advance(self, revision: int) -> None:
        if revision > self._revision:
            self._cells.clear()
            self._frames.clear()
            self._frame_rows = 0
            self._revision = revision

    def _frame(self, revision: int, positions: tuple[int, ...]) -> SharedFrame | None:
        """A revision identifies one immutable ordered window within this watch.

        Readers can miss different edits. Key by their exact ordered subset
        and bound total cached positions, including overlapping batches.
        """
        from chirp.realtime.events import SharedFrame

        if revision < self._revision:
            return None
        self._advance(revision)
        slot = self._frames.get(positions)
        if slot is None and self._frame_rows + len(positions) <= self._row.max_rows:
            slot = self._frames[positions] = SharedFrame()
            self._frame_rows += len(positions)
        return slot

    def _render(self, revision: int, edit: Fragment) -> str:
        # The SSE formatter calls synchronously on the watch's owning loop.
        # No await between lookup and publication, even under free threading.
        if asyncio.get_running_loop() is not self._owner._loop:
            raise RuntimeError("Render shared rows on the watch's owning loop.")
        item = edit.context[self._row.item]
        key = item.id
        self._advance(revision)
        if revision == self._revision:
            hit = self._cells.get(key)
            if hit is not None and hit[0] is item:
                return hit[1]

        html = Context().run(self._render_cell, item)
        if not html.strip():
            raise ValueError("The shared row block must render nonempty HTML.")
        # A delayed consumer may finish an older revision. Never turn back
        # the cache or retain unbounded sets of edits from lagging clients.
        if revision == self._revision and len(self._cells) < self._row.max_rows:
            self._cells[key] = item, html
        return html

    def _render_cell(self, item: T) -> str:
        # Exclude model methods, computed properties, markup subclasses
        # and arbitrary objects with access to ambient state.
        fields = {name: getattr(item, name) for name in self._owner._window.columns}
        if any(
            type(value) not in (str, int, float, bool, bytes, type(None))
            for value in fields.values()
        ):
            raise TypeError("Shared rendering requires plain scalar fields on every row.")
        return self._template.render_block(
            self._row.block, {self._row.item: SimpleNamespace(**fields)}
        )


class _PollGroup:
    """Readers with the same interval can use one timer on their owning loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop, interval: float):
        self.ready = asyncio.Event()
        self.waiters = 0
        self.timer = loop.call_later(interval, self.ready.set, context=Context())


class Burrow[T]:
    """One loop-local, authorized partition of a Window. Share only the immutable row data."""

    def __init__(
        self, db: Database, window: Window, model: type[T], tenant: int, partition: int
    ) -> None:
        self._validated = False
        self._db = db
        self._window = window
        self._model = model
        self._key = (tenant, partition)
        self._sql, self._params = _bind_params(
            _compiled_statement(_meta(model)), "sqlite", {"scope": tenant, "partition": partition}
        )
        point = replace(_meta(model), sql=window._select(point=True))
        self._point_sql = _compiled_statement(point)
        self._loop = asyncio.get_running_loop()
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._last: Snapshot[T] | None = None
        self._polling: asyncio.Event | None = None
        self._groups: dict[float, _PollGroup] = {}
        self._checked = -float("inf")
        self._versions_sql = " ".join(
            (
                "SELECT revision, touched, run_base, patchable FROM",
                window._versions,
                "WHERE tenant=? AND part=?",
            )
        )

    @classmethod
    async def open(
        cls, db: Database, window: Window, model: type[T], *, tenant: int, partition: int
    ) -> Burrow[T]:
        if type(tenant) is not int or type(partition) is not int:
            raise TypeError("Burrow tenant and partition keys must both be integers.")
        await window.validate(db, model)
        watch = cls(db, window, model, tenant, partition)
        watch._validated = True
        return watch

    def share_rows(
        self,
        row: RowBlock,
        *,
        template_name: str,
        source: str,
        delivery: Delivery = "html",
        transport: Transport | None = None,
    ) -> SharedRows[T]:
        """Compile an isolated block once. Reuse this handle only for identical viewers."""
        if asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("Create shared rows on the watch's owning loop.")
        return SharedRows(self, row, template_name, source, delivery, transport)

    def notify(self) -> None:
        """Wake this loop's subscribers after a commit. Polling covers missed signals."""
        if asyncio.get_running_loop() is not self._loop or _in_transaction():
            raise RuntimeError("Notify watchers on the owning loop only after commit.")
        self._checked = -float("inf")
        self._wake.set()
        self._wake = asyncio.Event()
        for group in self._groups.values():
            group.ready.set()
        self._groups.clear()

    async def _wait_for_group(self, wake: asyncio.Event, interval: float) -> None:
        if wake is not self._wake:
            return
        group = self._groups.get(interval)
        if group is None or group.ready.is_set():
            group = self._groups[interval] = _PollGroup(self._loop, interval)
        group.waiters += 1
        try:
            await group.ready.wait()
        finally:
            group.waiters -= 1
            if not group.waiters:
                group.timer.cancel()
                if self._groups.get(interval) is group:
                    del self._groups[interval]

    async def _poll(self, interval: float) -> Snapshot[T]:
        # Let one subscriber acquire the read lock. Wake all waiting readers
        # together instead of passing the lock through the entire fanout.
        if asyncio.get_running_loop() is not self._loop or _in_transaction():
            raise RuntimeError("Poll on the owning loop outside any transaction.")
        while self._polling is not None:
            await self._polling.wait()
        if self._last is not None and monotonic() - self._checked < interval:
            return self._last
        ready = self._polling = asyncio.Event()
        try:
            return await self.refresh(max_age=interval)
        finally:
            # On cancellation or a newer notification the next reader
            # checks freshness again and can take over the poll.
            self._polling = None
            ready.set()

    async def refresh(self, *, max_age: float = 0) -> Snapshot[T]:
        """Refresh now, or share a recent check for polling subscribers.

        The version and rows share one read snapshot. Publication follows
        successful checkout release. A failed refresh never consumes a revision.
        """
        if not self._validated:
            raise RuntimeError("Use await Burrow.open() to validate the window before watching.")
        if asyncio.get_running_loop() is not self._loop or _in_transaction():
            raise RuntimeError("Refresh on the owning loop outside any transaction.")
        async with self._lock:
            last = self._last
            if last is not None and monotonic() - self._checked < max_age:
                return replace(last, decision="shared")
            # Task.cancel() can abandon an AnyIO worker mid-read. Keep the
            # pool lease and this lock until the worker has ended its snapshot,
            # even on repeated native cancellation or a cancelled AnyIO scope.
            wake = self._wake
            task = asyncio.create_task(self._read())
            try:
                result = await asyncio.shield(task)
            except asyncio.CancelledError:
                with anyio.CancelScope(shield=True):
                    while not task.done():
                        try:
                            await asyncio.shield(task)
                        # silent: Drain the reader before re-raising the original cancellation.
                        except asyncio.CancelledError:
                            continue
                    task.result()
                raise
            self._last = result
            if wake is self._wake:
                self._checked = monotonic()
            return result

    async def _read(self) -> Snapshot[T]:
        async with self._db._connection() as connection:
            sqlite: AsyncConnection = connection
            try:
                return await sqlite.read_snapshot(self._probe)
            except sqlite3.Error as exc:
                raise QueryError(str(exc)) from exc

    def _probe(self, conn: sqlite3.Connection) -> Snapshot[T]:
        # The async owner holds the lock for this one synchronous call. Both
        # statements use the checked-out connection, never the writer lock.
        last = self._last
        start = monotonic()
        mark = conn.execute(self._versions_sql, self._key).fetchone()
        self._db._log_query(self._versions_sql, self._key, monotonic() - start)
        revision = mark[0] if mark else 0
        if last is not None:
            if revision == last.revision:
                return replace(last, revision=revision, decision="clean")
            # run_base precedes the latest nondecreasing run of touched IDs.
            # If the run covers every unseen change, its final ID bounds the
            # entire burst. A decrease resets the proof, forcing a safe reload.
            if (
                mark is not None
                and mark[2] <= last.revision < revision
                and last.cutoff is not None
                and mark[1] < last.cutoff
            ):
                return replace(last, revision=revision, decision="below-limit", patch_index=None)
            if (
                mark is not None
                and revision == last.revision + 1
                and mark[3]
                # IDs are descending. Locate the edit without scanning the window twice.
                and (position := bisect_left(last.ids, -mark[1], key=neg)) < len(last.ids)
                and last.ids[position] == mark[1]
            ):
                # Same primary key, visibility and partition prove that no
                # membership or order changed. Reuse all other frozen rows.
                params = {"partition": self._key[1], "scope": self._key[0], "item": mark[1]}
                start = monotonic()
                record = conn.execute(self._point_sql, params).fetchone()
                self._db._log_query(self._point_sql, tuple(params.values()), monotonic() - start)
                if record is not None:
                    updated = tuple(map_rows(self._model, [dict(record)]))
                    if self._same(updated, (last.rows[position],)):
                        return replace(last, revision=revision, decision="equal", patch_index=None)
                    rows = last.rows[:position] + updated + last.rows[position + 1 :]
                    return replace(
                        last,
                        rows=rows,
                        revision=revision,
                        decision="changed",
                        patch_index=position,
                        addressable=last.addressable and self._matches_id(updated[0], mark[1]),
                    )
        # Exact scoped SQL and row mapping used by Shape.fetch. Prepare the
        # invariant bindings at open time instead of parsing for every viewer.
        start = monotonic()
        records = [dict(row) for row in conn.execute(self._sql, self._params)]
        self._db._log_query(self._sql, self._params, monotonic() - start)
        # Always compare against the raw SQL order key, even if a Shape
        # normalizes the ID while constructing its application-facing row.
        ids = tuple(row["id"] for row in records)
        cutoff = ids[-1] if len(ids) == self._window.limit else None
        rows = tuple(map_rows(self._model, records))
        addressable = all(self._matches_id(row, key) for row, key in zip(rows, ids, strict=True))
        if last is not None and self._same(rows, last.rows):
            return Snapshot(last.rows, revision, "equal", cutoff, ids, addressable)
        return Snapshot(
            rows, revision, "initial" if last is None else "changed", cutoff, ids, addressable
        )

    @staticmethod
    def _matches_id(row: T, key: int) -> bool:
        value = getattr(row, "id", None)
        return type(value) is int and value == key

    def _same(self, left: tuple[T, ...], right: tuple[T, ...]) -> bool:
        # A user-defined __eq__ or field(compare=False) cannot hide an edit.
        if len(left) != len(right):
            return False
        for a, b in zip(left, right, strict=True):
            for field in self._window.columns:
                x, y = getattr(a, field), getattr(b, field)
                if type(x) is not type(y) or x != y:
                    return False
                # Equal IEEE zeros can still render differently.
                if isinstance(x, float) and x == 0 and x.hex() != y.hex():
                    return False
        return True

    def _delta(
        self,
        previous: Snapshot[T],
        current: Snapshot[T],
        row: RowBlock,
        full: Fragment,
        shared: SharedRows[T] | None,
    ) -> Fragment | FragmentDelta | None:
        """Diff against this connection's last output, never just the shared latest read."""
        from chirp.realtime.events import FragmentDelta
        from chirp.templating.returns import Fragment

        if not (previous.addressable and current.addressable):
            return full
        if previous.ids is not current.ids and previous.ids != current.ids:
            return full
        if current.patch_index is not None and current.revision == previous.revision + 1:
            positions = (current.patch_index,)
        else:
            # Coalesced writes, or a subscriber that missed one or more
            # shared snapshots. Bound the patch set before invoking Kida.
            changed = []
            for i, (a, b) in enumerate(zip(previous.rows, current.rows, strict=True)):
                if a is not b and not self._same((a,), (b,)):
                    changed.append(i)
                    if len(changed) > row.max_rows:
                        return full
            if not changed:
                return None
            positions = tuple(changed)

        frame = None
        if shared is not None and shared._delivery != "html":
            frame = shared._frame(current.revision, positions)
            if frame is not None and frame.body is not None:
                # No edit objects or renderer needed on a hit. Legacy and
                # recovering connections still have their private fallback.
                return FragmentDelta(full, (), frame=frame)
        edits = []
        for i in positions:
            key = current.ids[i]
            context: dict[str, Any] = {row.item: current.rows[i]}
            edits.append(
                Fragment(
                    full.template_name,
                    row.block,
                    target=f"{row.prefix}{key}",
                    swap="innerHTML",
                    **context,
                )
            )
        render = partial(shared._render, current.revision) if shared is not None else None
        return FragmentDelta(full, tuple(edits), render, frame)

    def stream(
        self,
        index: DependencyIndex,
        path: str,
        *,
        authorize: Callable[[int, int], Awaitable[bool]],
        interval: float = 0.5,
        row: RowBlock | SharedRows[T] | None = None,
    ) -> EventStream:
        """Emit initial and changed blocks only.

        Authorize the route before opening SSE. The callback must consult current
        access. On denial, render an empty tuple once and close. The block must
        render a nonempty wrapper even for zero rows, as required by Chirp SSE.
        """
        from chirp.realtime.events import DirectEventStream, EventStream
        from chirp.templating.returns import Fragment

        blocks = index.affected_blocks(frozenset({path}))
        if len(blocks) != 1 or not path.isidentifier() or path in {"target", "swap"}:
            raise ValueError("Burrow requires a simple context name with one registered block.")
        if not 0 < interval < float("inf"):
            raise ValueError("Expected a finite positive poll interval measured in seconds.")

        block = blocks[0]
        shared = None
        if isinstance(row, SharedRows):
            if row._owner is not self or row._name != block.template_name:
                raise ValueError("Shared rows belong to a different watch or template.")
            shared = row
            row = row._row
        if row is not None and (row.block == block.block_name or row.item == path):
            raise ValueError("Row and list must have different block and variable names.")

        async def generate() -> AsyncIterator[Fragment | FragmentDelta]:
            previous: Snapshot[T] | None = None
            while True:
                wake = self._wake
                if not await authorize(*self._key):
                    cleared: dict[str, Any] = {path: ()}
                    yield Fragment(
                        block.template_name, block.block_name, target=block.target_id, **cleared
                    )
                    return
                current = await self.refresh() if previous is None else await self._poll(interval)
                if (
                    previous is None
                    or current.rows is not previous.rows
                    or (current.ids is not previous.ids and current.ids != previous.ids)
                ):
                    allowed = await authorize(*self._key)
                    context: dict[str, Any] = {path: current.rows if allowed else ()}
                    full = Fragment(
                        block.template_name, block.block_name, target=block.target_id, **context
                    )
                    if not allowed:
                        yield full
                        return
                    if row is None or previous is None:
                        yield full
                    else:
                        delta = self._delta(previous, current, row, full, shared)
                        if delta is not None:
                            yield delta
                previous = current
                # Capture the event before the read. A commit during a read,
                # render or slow send must not be lost between yields.
                if shared is not None and shared._delivery == "direct":
                    await self._wait_for_group(wake, interval)
                else:
                    # silent: A timeout triggers the next poll when no commit wakes the reader.
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(wake.wait(), interval)

        if shared is not None and shared._delivery == "direct":
            return DirectEventStream(generate(), transport=shared._transport)
        return EventStream(generate())
