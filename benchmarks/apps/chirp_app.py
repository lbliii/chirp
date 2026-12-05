"""Chirp benchmark app — JSON, CPU, DB, and template workloads."""

import os
from dataclasses import replace

from kida import DictLoader, Environment
from pounce.sync_protocol import RawResponse

from benchmarks.apps.workloads import (
    JSON_PAYLOAD,
    KIDA_TEMPLATE,
    TEMPLATE_ITEMS,
    TEMPLATE_TITLE,
    cpu_work,
    fetch_db_rows,
)
from chirp import App, AppConfig, Template


class ObservedApp(App):
    """Label the response at the entry point that actually served it."""

    def handle_sync(self, raw):
        response = super().handle_sync(raw)
        if isinstance(response, RawResponse):
            return replace(response, headers=(*response.headers, (b"x-chirp-bench-path", b"fused")))
        return response

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await super().__call__(scope, receive, send)

        async def observe(message):
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", ()), (b"x-chirp-bench-path", b"asgi")]
                message = {**message, "headers": headers}
            await send(message)

        await super().__call__(scope, receive, observe)


# worker_mode from CHIRP_WORKER_MODE (sync | async | auto) for benchmark variants
worker_mode = os.environ.get("CHIRP_WORKER_MODE", "auto")
# Normalized config: no request queue (avoids 503s under burst, matches FastAPI/Flask)
# Host validation and framework asset serving remain in the compiled middleware.
app_class = ObservedApp if os.environ.get("CHIRP_BENCH_OBSERVE_PATH") == "1" else App
app = app_class(
    AppConfig(
        debug=False,
        workers=10,
        request_queue_enabled=False,
        worker_mode=worker_mode,
        safe_target=False,
        static_dir=None,
        sse_lifecycle=False,
    ),
    kida_env=Environment(loader=DictLoader({"bench.html": KIDA_TEMPLATE})),
)


@app.route("/json")
def json_handler() -> dict:
    return JSON_PAYLOAD


@app.route("/cpu")
def cpu_handler() -> dict:
    cpu_work()
    return {"message": "done", "result": 1}


@app.route("/db")
def db_handler() -> dict:
    return {"rows": fetch_db_rows()}


@app.route("/template")
def template_handler() -> Template:
    return Template("bench.html", title=TEMPLATE_TITLE, items=TEMPLATE_ITEMS)
