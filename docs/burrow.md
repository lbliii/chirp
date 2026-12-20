# Burrow · watch one SQLite list

Suppose a board shows its 50 newest posts. Editing an older post rarely changes
that list. Burrow tracks edits with SQLite triggers so it can often skip a full
read, even when another process made the edit.

Burrow shipped in Chirp 0.15.1 as an **opt-in SQLite experiment**. The private
`chirp.data._burrow` API can change. A scoped Shape defines the rows. Ordinary
apps keep their existing query path and install no triggers. You need no extra
dependencies or background service.

Before connecting a browser, [check who can share a watch](https://lbliii.github.io/chirp/docs/build-apps/streaming-updates/burrow/).
Each viewer needs a current access check. Reconnecting viewers get a fresh list
and can miss intermediate edits.

## Try a watched read

In a Python 3.14 virtual environment, run `python -m pip install bengal-chirp`. Save this as `watch.py` and run `python watch.py`. It uses an in-memory database. The [benchmark](../benchmarks/burrow.py) and [integration tests](../tests/test_burrow.py) use file-backed databases.

```python
import asyncio
from dataclasses import dataclass

from chirp.data import Database, shape
from chirp.data._burrow import Burrow, Window

recent = Window(
    table="posts", tenant="tenant_id", partition="board_id",
    columns=("id", "title"), limit=2, visible="published",
)


@shape(recent.sql, scope=recent.tenant)
@dataclass(frozen=True, slots=True)
class RecentPost:
    id: int
    title: str


async def main():
    async with Database("sqlite:///:memory:") as db:
        await db.execute_script("""
            CREATE TABLE posts (
                id INTEGER PRIMARY KEY,
                tenant_id INTEGER NOT NULL, board_id INTEGER NOT NULL,
                title TEXT NOT NULL, body TEXT, published INTEGER NOT NULL
            );
            CREATE INDEX latest ON posts(tenant_id, board_id, published, id DESC);
            INSERT INTO posts VALUES
                (1, 8, 9, 'One', '', 1), (2, 8, 9, 'Two', '', 1), (3, 8, 9, 'Three', '', 1);
        """)
        # Install once on a fresh database. Review and version this SQL for a real app.
        await db.execute_script(recent.migration())
        feed = await Burrow.open(db, recent, RecentPost, tenant=8, partition=9)
        assert (await feed.refresh()).decision == "initial"
        await db.execute("UPDATE posts SET body = 'edit' WHERE id = 3")
        assert (await feed.refresh()).decision == "clean"
        await db.execute("UPDATE posts SET title = 'archive' WHERE id = 1")
        assert (await feed.refresh()).decision == "below-limit"
        await db.execute("UPDATE posts SET published = 0 WHERE id = 3")
        result = await feed.refresh()
        assert result.decision == "changed"
        assert [row.title for row in result.rows] == ["Two", "archive"]
        print([row.title for row in result.rows])


asyncio.run(main())
```

Expect `['Two', 'archive']`. Renaming the oldest post had no visible effect
until the newest post disappeared. The assertions check each decision.

## Connect a named block

Use one watch per event loop, database, window and authorized tenant/partition. Hold it in worker-local application state while that group is active. The host owns its lifetime. Release unused references. Burrow does not keep a global cache. With no subscriber or explicit refresh, there is no polling. Installed triggers still run on writes.

Register one self-contained block with the normal `DependencyIndex`. Give it a nonempty wrapper or explicit empty state. Chirp refuses to stream an empty string. On revocation this same block receives an empty tuple. Its wrapper must be safe to show without access. Do not put a private header or an independent data lookup inside it.

```html
{% block titles %}
<ol>{% for post in posts %}<li>{{ post.title }}</li>{% end %}</ol>
{% end %}
```

```python
from chirp.pages.reactive import BlockRef, DependencyIndex

index = DependencyIndex()
index.register("posts", BlockRef("feed.html", "titles"))

# Call from a route after authorization. Resolve the actor and board server-side.
def live_titles(feed, actor, current_access):
    async def allowed(tenant, board):
        return await current_access(actor, tenant, board)

    return feed.stream(index, "posts", authorize=allowed, interval=0.5)
```

Protect the page and stream routes before returning the response. Never derive access from client-supplied IDs alone. The callback checks current permission before refreshing and again before delivering a changed result. Resolve membership from current state, since the connection's identity can outlive a session change. A denial emits an empty list and closes the stream. Treat connection failure and authorization errors as a reason to clear private UI in the client. Already delivered data cannot be recalled.

Every permitted viewer of a watch must see exactly the same rows. Keep personalized filtering, context-dependent row constructors and per-user projections on the normal request path. The host authorizes direct calls to `refresh()`. By default, only row results are shared. Each stream renders its own Fragment. The latest state replaces earlier states, so a slow reader can miss intermediate changes. A new connection always requests a fresh check. No replay or exactly-once delivery is promised.

## Render only changed rows

For managed htmx 4 streams, opt in when each row has an independent interior. Keep one Kida definition and call it from both named blocks. The browser owns the stable `li` elements between snapshots. The optional `line` block renders just the contents of one of those elements.

```html
<div hx-sse:connect="/live"></div>
{% def cell(post) %}<b>{{ post.title }}</b>{% end %}
<div id="titles">{% block titles %}<ol>
{% for post in posts %}<li id="post-{{ post.id }}">{{ cell(post) }}</li>{% end %}
</ol>{% end %}</div>
{% if post is defined %}{% block line %}{{ cell(post) }}{% end %}{% end %}
```

Use the same registered `titles` block and access callback as above. Set `htmx=True` in `AppConfig`. Replace the route's return statement with the following.

```python
from chirp.data._burrow import RowBlock

return feed.stream(
    index, "posts", authorize=allowed, interval=0.5,
    row=RowBlock("line", "post", "post-", max_rows=16),
)
```

Call `feed.notify()` on the owning loop **after commit** to wake connected readers immediately. Both benchmark modes do this. Notifications coalesce. They carry no user data and grant no access. The ordinary poll still checks for changes from other workers, external writers and missed notifications. Never rely on this signal for correctness or as a cross-process broadcast.

- Initial connections and reconnects get a complete list. Each subscriber compares against its own previous snapshot. A single proven point edit uses the changed index directly. A lagging subscriber or coalesced edit compares field values and types across the ordered window. Reverted edits can disappear entirely.
- With stable IDs, Chirp sends one SSE message containing one targeted `innerHTML` partial per changed row. Kida renders only those interiors. If a row fails to render, the batch is discarded and the full block is attempted. An event render failure forces a complete snapshot on the next changed delivery.
- A membership or order change, remapped IDs, more than `max_rows` edits or a legacy client gets the full block. Revocation clears it. Omit `row` for ordinary block delivery.
- Reserve the prefix for this list. Each HTML ID must equal the prefix plus the unmodified integer key and occur exactly once in the document. Row content must be nonempty, deterministic and depend only on that row. Keep changing attributes **inside** the stable wrapper. Aggregates, loop position, neighboring rows, external DOM mutations and client-side reordering invalidate this contract. The server cannot detect a missing target. Reconnect to resynchronize.
- A point edit still copies a tuple of references, logs a version and point read, checks authorization and, by default, renders separately per subscriber. Larger bursts can still require a complete SQL reload even when Kida only renders a few rows.

## Share an identical row among viewers

Use `share_rows` when every authorized viewer in a group receives **exactly the same row HTML**. Build one handle with the watch in worker-local state. Reuse it across connections. The source below is the same trusted Kida page used by the application, including its `cell` definition and `line` block.

```python
from pathlib import Path
from chirp.data._burrow import RowBlock

# Once on the watch's event loop, after opening the watch.
common = feed.share_rows(
    RowBlock("line", "post", "post-"),
    template_name="feed.html",
    source=Path("templates/feed.html").read_text(encoding="utf-8"),
    delivery="direct",
)

# In each authorized stream route, with a distinct current-access callback.
def live_titles(feed, common, actor, current_access):
    async def allowed(tenant, board):
        return await current_access(actor, tenant, board)

    return feed.stream(index, "posts", authorize=allowed, row=common)
```

The handle binds to a single watch and template name. Other watches cannot use it, even when their SQL keys match. Separate handles isolate distinct presentations. The app must select the correct group from trusted server state. Use ordinary `RowBlock` for personalized views, request-derived permissions in markup, locale or time-zone differences, per-user actions and tokens. The shared renderer never inspects client-supplied cache keys.

**What is shared.** Kida renders each requested row on demand, synchronously on the owning loop. The cache holds at most `max_rows` immutable row references and their HTML for the latest rendered revision. The key includes row identity, so a custom equality method cannot alias two versions. Partial batches can share overlapping rows. A delayed delivery for an older revision renders separately and cannot displace newer results. Overflow stays uncached. Dropping the handle releases its cache. Replace the handle and reconnect on template changes.

**What stays separate.** Each subscription has its own access checks before reading and before yielding changed data, previous snapshot, target selection, network writes and backpressure. A denial clears that subscriber’s list and ends its stream. First loads, full-list fallbacks, revocations and legacy connections render privately. Concurrent readers awaiting one poll wake together. A cancellation lets another reader take over. Other workers and event loops have their own watches and render caches.

**Template contract.** Use trusted, standalone, deterministic Kida row blocks. The renderer runs with an empty Python context and its own autoescaping, strict Kida environment using Chirp's default whitespace settings. It sees only a copy of declared scalar fields, with no model methods, application loaders, template globals or custom filters. It cannot reproduce application-specific overrides, optional undefined values or model behavior. A missing dependency or an empty render falls back to a private full block. Compare output with the normal route before enabling sharing. These constraints protect viewer isolation for application-owned templates. Never compile untrusted source.

### Reuse the complete event

Select `delivery="direct"` to reuse bytes and connection tasks on managed htmx 4 streams. Omitting `delivery` preserves the original `"html"` behavior. The first eligible reader renders the ordered changes, produces the SSE lines and encodes the final UTF-8 body. Once that succeeds, matching readers can send the same immutable bytes. Each send uses a fresh ASGI message. No socket, request, authorization result, full-list fallback, error or heartbeat is shared.

The frame belongs to one `SharedRows` handle, revision and ordered tuple of positions. A slow viewer needing changes at positions 1 and 3 cannot receive a peer's update for position 3 alone. The sum of retained positions across batches is bounded by `max_rows`. Older and over-budget cache entries cannot evict newer frames. A revision change retires the old cache at the next patch. Existing in-flight writes may still own their bytes.

| `share_rows` option | Row rendering | SSE encoding | Connection scheduling |
|---|---|---|---|
| `delivery="html"` | Shared | Per reader | Separate task for each next event |
| `delivery="frame"` | Shared | Once per matching batch | Separate task for each next event |
| `delivery="direct"` | Shared | Once per matching batch | Existing producer awaits the next event and sends it |

Direct delivery adds one sleeping heartbeat task per connection and serializes its writes with that connection's producer. Matching poll intervals on a watch use a single timer. The last departing waiter cancels it. A late joiner can wake early and reuse a recent check. Call `notify()` after commit exactly as before. A slow send only holds back that connection. The normal monitor and deployment drain still close each stream independently.

Return the original stream from the route. Wrapping its iterator in another `EventStream` selects ordinary task scheduling. Direct authorization callbacks run on the producer task and must clean up any temporary context changes. Ordinary streams and `RowBlock` without a shared handle retain their existing scheduling.

### Share HTTP/1 chunks with Pounce

With the matching experimental Pounce build, create one binding per watch, serving loop and output policy. The transport is optional. Omit it for ordinary ASGI delivery or older Pounce versions.

```python
from pounce._response_frame import ChunkedSSE
from pounce.asgi._fanout import SSEFanout

group = SSEFanout(framer=ChunkedSSE)
common = feed.share_rows(
    RowBlock("line", "post", "post-"),
    template_name="feed.html",
    source=Path("templates/feed.html").read_text(encoding="utf-8"),
    delivery="direct",
    transport=group.bind,
)
```

Chirp enters the binding only while sending managed htmx 4 response headers. Pounce verifies chunk framing on each response and reuses the last immutable chunk when viewers submit the same body object. The group retains that chunk until replacement or disposal. Keep watches, groups and templates scoped to the same audience. Each viewer still awaits its own permission checks and writes. Pounce's separate broadcast hub targets identical streams with synchronous policies. Burrow needs asynchronous access checks and per-reader catch-up.

To check the complete route, run the following with the browser dependencies below and `POUNCE` set to the Pounce checkout.

```sh
PYTHONPATH="$POUNCE/src" PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_transport --viewers 1 4 16 --steps 5 --repeats 1
```

The four modes compare ordinary writes, immediate buffer reuse, queued writes and verified chunk reuse. The driver checks every browser, every socket and the exact wire bytes.

## How to read a decision

| Decision | SQLite work | Meaning |
|---|---|---|
| `shared` | None | Another refresh finished within the requested `max_age`. Explicit refresh defaults to zero. |
| `clean` | Version lookup | The partition's revision hasn't changed. |
| `below-limit` | Version lookup | All unseen changes are provably below a full list's last ID. |
| `equal` | Lookup and a row or list | Fields, types and order still match. Reuse the old tuple, including for dataclasses with custom comparison flags. |
| `initial` or `changed` | Lookup and a row or list | Publish a new snapshot. |

A trigger stores the revision, touched ID and revision before the latest nondecreasing run of touched IDs. Moves include both visible endpoints. A decreasing ID resets the run. When the cached revision falls inside that run, its last ID bounds every unseen change. A full list ending at ID 20 can ignore changes at 3, 4 and 6. An edit at 25 followed by 6 breaks the proof and forces a read. The cutoff uses the original SQL primary key. A hidden-to-visible row can enter the list even when its ID was never previously returned.

One visible update that preserves the ID, tenant, board and visibility can only change a single row. The trigger records that fact. Burrow reads that ID through the scoped Shape compiler, replaces one tuple entry and reuses every other row. Multiple edits beyond the cutoff proof, inserts, moves, deletes and visibility transitions fall back to the full window when needed. The default stream renders the full changed block. Row delivery can reuse the existing DOM for unchanged data.

One worker call reads the revision and any necessary rows from one SQLite snapshot. The Shape compiler supplies the scoped and bound statement at open time. The normal dataclass mapper constructs the result. The asyncio owner serializes refreshes for one watch. Cancellation drains the worker before the pool can reuse its connection. No SQLite transaction crosses an await in the worker. Polling streams share recent checks, while each waits independently between attempts. Allow for the interval, cache age, query time and client backpressure when evaluating freshness.

## Hard limits

- Flat, deterministic frozen Shapes with standard scalar fields only. The exact generated SELECT is required. It always orders by `id DESC`. Use positive limits and a covering partition/order index where appropriate.
- Require `id INTEGER PRIMARY KEY` as the sole unique key. Use distinct lowercase identifiers and integer, non-null tenant, partition and optional visibility columns. Visibility is exactly 1. Prefer strict SQLite tables. Other unique constraints make implicit REPLACE deletions ambiguous. Unsupported schemas and missing trigger definitions fail at open.
- Apply the exact generated DDL once through reviewed migrations. Keep the version table and triggers intact. There is one marker per touched partition, including deleted partitions. Account for this in retention planning. Pause readers, migrate and reopen watches after schema or plan changes, restore, trigger bypass or version cleanup. Validation runs at open. It does not continuously inspect schema.
- Run refresh outside write transactions. Updates to version rows commit or roll back with the writer. A watch is a latest-value read model, unsuitable for audit, counters that need every event or durable jobs.
- This pilot assumes ordinary Chirp SQLite checkouts. It reuses Shape compilation, mapping, logging and pooling directly. Applications that enforce policy by overriding `Database.fetch` must keep using that path. There is no automatic loader discovery, SQL parsing, PostgreSQL support or change to Plume.
- Compare against direct Shape reads before adopting it. At high write rates with all edits visible, the trigger and lookup add work. A mostly idle watched list still polls while connected.

## Measure locally

```sh
PYTHON_GIL=0 .venv/bin/python -m pytest tests/test_burrow.py
PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow --workers 1,2,4 --cycles 4 --repeats 6 --output /tmp/burrow-off.json
PYTHON_GIL=1 .venv/bin/python -m benchmarks.burrow --workers 1,2,4 --cycles 4 --repeats 6 --output /tmp/burrow-on.json
```

The benchmark rotates all six orderings of direct Shape reads, a prebound one-worker-call control, and Burrow. Each baseline knows the edited partition and skips unrelated columns. All three reuse unchanged results, compare rendered HTML after every burst and render only on change. One, two or four loop owners update four independent partitions in one WAL file. The amount of work stays fixed. Setup and summed worker write times are separate. Timed wall time includes writes, lookups, reads and named-block rendering. It excludes network transport, permission checks, idle polling and browser work. Worker write times overlap and can exceed wall time. Inspect individual samples for contention and compare both baselines. `rows_loaded` counts application result rows in this fixed-size fixture. Every list query returns 50 and each point query returns one. The counters exclude version metadata, SQLite internals, setup and triggers. A reduction in rows mapped does not imply fewer SQL statements.


## Measure the browser path

From the development checkout with Playwright Chromium installed, run the browser benchmark separately from the read benchmark.

```sh
uv sync --frozen --group dev --group browser --python 3.14t
PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_rows --sizes 10 50 500 2000 --steps 25 --repeats 6 --output /tmp/burrow-rows.json
```

[The browser benchmark](../benchmarks/burrow_rows.py) alternates full-block and row delivery, with identical single-row edits and a single public fixture viewer. Each trial uses a fresh file-backed SQLite database, a real localhost Pounce server and the repository's pinned htmx assets in headless Chromium. The full control already uses Burrow point reads and the post-commit wakeup. The GIL must stay disabled. The initial list, a two-row correctness probe and two warm-up edits are excluded.

Browser time runs from `fetch` to an observer seeing the expected updated DOM. It excludes paint. Server time runs from the POST entering ASGI until the SSE body reaches the send call. The two clocks overlap. Bytes count uncompressed SSE bodies, including framing, excluding HTTP and TCP overhead. Each `b` is one emitted cell. The driver checks all IDs and text, and counts changed cell node identities after each mutation. The integration test independently counts Kida row calls. Inspect raw samples for variability. This synthetic serial workload measures update latency. It does not measure multi-client throughput or parallel scaling.


## Measure subscriber fanout

Using the browser environment above, run both workloads.

```sh
PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_fanout --viewers 1 4 16 64 --steps 25 --repeats 4 --output /tmp/plain.json
PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_fanout --rich --viewers 1 4 16 64 --steps 25 --repeats 4 --output /tmp/rich.json
```

[The fanout driver](../benchmarks/burrow_fanout.py) times one POST until the last observed DOM change for each edit. Every viewer has a separate Chromium document and htmx SSE connection. Up to four frames share a browser context. Timing uses each controller's browser time origin and monotonic clock. The driver serializes writes, checks the expected text in every viewer, verifies final node identities, checks each connection's authorization calls and compares exact SSE payload digests. The default 50-row comparison alternates private rendering and shared HTML. Both modes share the same data watch and polling path. Rich rows add a link, eight linked tags and a character count.

Inspect `last_p50_ms` and `last_p95_ms` separately. `server_p50_ms` ends at the final ASGI send call. `kida_p50_ms` is the median summed duration of Kida row block calls per edit. The durations overlap. Startup, three warmup writes, paint and external policy lookups are outside the measurement. Browser scheduling, loopback sockets and host contention affect the result. These are synthetic fanout trials on one worker.

### Compare scheduling and framing

To isolate delivery from template work, keep shared Kida rendering enabled in all three modes.

```sh
PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_fanout --modes shared frame direct --viewers 1 4 16 64 128 --steps 25 --repeats 3 --output /tmp/wire-plain.json
PYTHON_GIL=0 .venv/bin/python -m benchmarks.burrow_fanout --rich --modes shared frame direct --viewers 1 4 16 64 128 --steps 25 --repeats 3 --output /tmp/wire-rich.json
```

The benchmark calls the historical HTML-only mode `shared`. Each trial rotates mode order. Every changed event is checked for identical bytes across viewers and runs. `encodes` counts targeted SSE encodes and `buffers` counts distinct live ASGI body objects. `handoffs` counts deliveries where authorization and the ASGI send ran in different Python tasks. This excludes the independent notifier, database, heartbeat, disconnect and network machinery. `spread_p50_ms` measures the median time between the first and last ASGI send entry per edit. Packet transmission and paint are outside that interval. A shared buffer still goes to each socket.
