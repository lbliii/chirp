"""Exercise a rolling deployment with actual Pounce sockets and published Plume."""

import asyncio
import json
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory

from plume.chirp_plugin import PlumeRoutes
from plume.live_sqlite import SQLiteLiveHub
from pounce import ServerConfig
from pounce.net.listener import create_listener
from pounce.worker import Worker

from chirp import AppConfig
from chirp.middleware.auth import AuthConfig
from chirp.production import ProductionProfile, RequestResource, Tenant
from chirp.templating.returns import Suspense

PAGE = """@plume 1
title = "Updates"

@data
[types.Item]
text = "str"
[tenant]
type = "str"
input = true
[feed]
type = "list[Item]"
value = []

@layout
<ul id="feed">{% block items %}{% for item in feed %}<li>{{ item.text }}</li>{% end %}{% end %}</ul>

@live
[updates]
topic = "feed/{tenant}"
block = "items"
element = "feed"
data = "feed"
mode = "append"
keep = 10
"""
PANEL = """<div id="item">{% block item %}{% if item is deferred %}pending{% else %}{{ item }}{% end %}{% end %}</div>"""


@dataclass
class Member:
    id: str
    is_authenticated: bool = True


async def verify(token):
    return Member(token) if token in {"east", "west"} else None


def resolve(request):
    name = request.user.id
    if request.path in ("/panel", f"/t/{name}"):
        return name
    return None


@contextmanager
def serving(app, generation):
    config = ServerConfig(host="127.0.0.1", port=0, access_log=False, shutdown_timeout=4)
    with create_listener(config) as listener:
        worker = Worker(config, app, listener, generation=generation)
        thread = threading.Thread(target=worker.run, daemon=True)
        thread.start()
        try:
            yield worker, thread, listener.getsockname()[1]
        finally:
            if thread.is_alive():
                worker.shutdown()
                thread.join(6)
            assert not thread.is_alive(), "retired worker did not exit"


@contextmanager
def get(port, path, token="east", cursor=None):
    client = HTTPConnection("127.0.0.1", port, timeout=7)
    headers = {"Authorization": f"Bearer {token}"}
    if cursor is not None:
        headers["Last-Event-ID"] = cursor
    try:
        client.request("GET", path, headers=headers)
        with client.getresponse() as response:
            yield response
    finally:
        client.close()


def frame(response):
    cursor = None
    for line in response:
        if line.startswith(b"id: "):
            cursor = line[4:].strip().decode()
        if line.startswith(b"data: "):
            assert response.readline().strip() == b""
            return cursor, json.loads(line[6:])
    raise AssertionError("live stream ended before expected update")


def check(folder: Path):
    page = folder / "pages/t/{tenant}/page.plume"
    page.parent.mkdir(parents=True)
    page.write_text(PAGE)
    (folder / "layout.html").write_text(PANEL)
    (folder / "panel.html").write_text('{% extends "layout.html" %}')
    hub = SQLiteLiveHub(folder / "live.db", poll_interval=0.025)
    journal = []
    draining = threading.Event()

    @contextmanager
    def lease(request, tenant):
        key = (tenant.id, request.path)
        journal.append(("opened", key))
        try:
            yield key
        finally:
            journal.append(("closed", key))

    app = ProductionProfile(
        config=AppConfig(
            env="production",
            allowed_hosts=("127.0.0.1",),
            secret_key=token_urlsafe(40),
            template_dir=folder,
            managed_assets="bundle",
        ),
        auth=AuthConfig(verify_token=verify),
        resolve_tenant=resolve,
        resources=(RequestResource(tuple, lease),),
    ).build()

    @app.route("/panel")
    async def panel(tenant: Tenant):
        async def item():
            if not await asyncio.to_thread(draining.wait, 5):
                raise TimeoutError("no drain while rendering")
            return f"finished-{tenant.id}"

        return Suspense("panel.html", item=item())

    app.mount("/", PlumeRoutes(folder / "pages", live=hub))
    app.freeze()

    async def observed(scope, receive, send):
        await app(scope, receive, send)
        if scope["type"] == "pounce.worker.draining" and scope["generation"] == 1:
            draining.set()

    with serving(observed, 1) as (worker, thread, old), serving(observed, 2) as (_, _, new):
        with get(old, "/t/east") as page_response:
            html = page_response.read().decode()
            assert page_response.status == 200, (page_response.status, html[:300])
            manifest = json.loads(html.split("data-plume-live>")[1].split("</script>")[0])
        url = "/t/east?plume-live=1&since=0&generation=" + manifest["generation"]
        with get(old, url) as stream, get(new, url) as replacement, get(old, "/panel") as panel:
            assert frame(stream)[1] == frame(replacement)[1] == {"m": "hello"}
            first = str(hub.publish("feed/east", [{"text": "first"}]))
            assert (
                frame(stream)
                == frame(replacement)
                == (first, {"m": "append", "s": "updates", "html": "<li>first</li>"})
            )
            shell = b""
            while b"pending" not in shell:
                chunk = panel.read1()
                assert chunk, shell
                shell += chunk
            worker.start_draining()
            assert stream.read() == b"", "stream must finish with a clean HTTP terminator"
            assert b"finished-east" in panel.read()
            thread.join(5)
            assert draining.is_set()
            assert not thread.is_alive()
            assert journal.count(("closed", ("east", "/t/east"))) == 2
            hub.publish("feed/west", [{"text": "private"}])
            second = str(hub.publish("feed/east", [{"text": "second"}]))
            with get(new, url, token="west", cursor=first) as denied:
                assert denied.status == 403
            with get(new, url, cursor=first) as resumed:
                assert frame(resumed)[1] == {"m": "hello"}
                expected = (second, {"m": "append", "s": "updates", "html": "<li>second</li>"})
                assert frame(resumed) == frame(replacement) == expected
                # Replay must transition directly to new events without duplicating the last row.
                third = str(hub.publish("feed/east", [{"text": "third"}]))
                assert (
                    frame(resumed)
                    == frame(replacement)
                    == (third, {"m": "append", "s": "updates", "html": "<li>third</li>"})
                )
    assert Counter(key for event, key in journal if event == "opened") == Counter(
        key for event, key in journal if event == "closed"
    ), journal


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        check(Path(directory))
