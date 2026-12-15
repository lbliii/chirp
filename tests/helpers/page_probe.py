"""Exercise the public contract hook with a real diagnostic GET."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from chirp.app.diagnostics import probe_page
from chirp.contracts import ContractIssue, Severity


def register_probe(app, probes=None):
    def check(snapshot, result):
        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(copy_context().run, asyncio.run, probe_page(app, "/")).result()
        if probes is not None:
            probes.append(response.text)
        elif response.text.startswith("interactive"):
            result.issues.append(
                ContractIssue(
                    severity=Severity.ERROR, category="probe", message="rejected interactive page"
                )
            )

    app.register_contract_check(check)
