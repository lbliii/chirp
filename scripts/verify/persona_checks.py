#!/usr/bin/env python3
"""Deterministic persona checks for the verify-chirp skill.

Usage (from the chirp repo root, with the dev + browser groups installed):

    PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py developer --port 8775
    PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py end-user  --port 8775
    PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py operator  --port 8785
    PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py downstream --furatena /path/to/furatena

Each run writes evidence to .verify-artifacts/<persona>/<run-id>/ (report.json,
report.md, plus screenshots/logs) and exits non-zero if any check fails.
Servers are started on the requested loopback port and stopped by the PID this
script started (plus its children). Port 8140 is never used.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHIRP = REPO / ".venv" / "bin" / "chirp"
PYTHON = REPO / ".venv" / "bin" / "python"
ALLOWED_PORTS = {8775, 8776, 8785, 8786}
FORBIDDEN_PORTS = {8140}


class Report:
    def __init__(self, persona: str, out: Path) -> None:
        self.persona = persona
        self.out = out
        self.checks: list[dict] = []
        self.notes: list[str] = []
        out.mkdir(parents=True, exist_ok=True)

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
        return bool(ok)

    def finish(self, sha: str) -> int:
        failed = [c for c in self.checks if not c["ok"]]
        data = {
            "persona": self.persona,
            "commit": sha,
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "passed": len(self.checks) - len(failed),
            "failed": len(failed),
            "checks": self.checks,
            "notes": self.notes,
        }
        (self.out / "report.json").write_text(json.dumps(data, indent=2) + "\n")
        lines = [
            f"# verify-chirp: {self.persona}",
            "",
            f"- commit: {sha}",
            f"- result: {'PASS' if not failed else 'FAIL'} ({data['passed']} passed, {data['failed']} failed)",
            "",
            "| Check | Result | Detail |",
            "|---|---|---|",
        ]
        for c in self.checks:
            detail = c["detail"].replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {detail} |")
        if self.notes:
            lines += ["", "## Notes", ""] + [f"- {n}" for n in self.notes]
        (self.out / "report.md").write_text("\n".join(lines) + "\n")
        print(f"evidence: {self.out}")
        return 1 if failed else 0


def git_sha() -> str:
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True
    ).stdout.strip()


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


class Server:
    """Start a chirp example/app on a loopback port; stop only what we started."""

    def __init__(self, cwd: Path, port: int, log: Path, command: str = "dev", app: str = "app:app"):
        if port in FORBIDDEN_PORTS or port not in ALLOWED_PORTS:
            raise SystemExit(
                f"port {port} is not an allowed verification port {sorted(ALLOWED_PORTS)}"
            )
        self.cwd, self.port, self.log, self.command, self.app = cwd, port, log, command, app
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> Server:
        if port_busy(self.port):
            raise SystemExit(
                f"port {self.port} is already in use; refusing to drive someone else's server"
            )
        env = dict(os.environ, PYTHON_GIL="0", PYTHONPATH=str(self.cwd))
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.log, "w")
        self.proc = subprocess.Popen(
            [str(CHIRP), self.command, self.app, "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=self.cwd,
            env=env,
            stdout=self._fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"server exited early; see {self.log}")
            if port_busy(self.port):
                return self
            time.sleep(0.2)
        raise SystemExit(f"server on {self.port} not ready in 30s; see {self.log}")

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait(timeout=5)
        self._fh.close()
        deadline = time.time() + 5
        while port_busy(self.port) and time.time() < deadline:
            time.sleep(0.2)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Client:
    """Tiny cookie-aware HTTP client that does not follow redirects."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect
        )

    def request(self, path: str, data: dict | None = None, headers: dict | None = None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        # Only loopback http URLs built by this script are opened.
        req = urllib.request.Request(self.base + path, data=body, headers=headers or {})  # noqa: S310
        t0 = time.perf_counter()
        try:
            resp = self.opener.open(req, timeout=15)
            status, hdrs, content = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, hdrs, content = e.code, e.headers, e.read()
        return status, hdrs, content.decode("utf-8", "replace"), time.perf_counter() - t0


def run_cli(args: list[str], cwd: Path, log: Path | None = None) -> tuple[int, str]:
    env = dict(os.environ, PYTHON_GIL="0", PYTHONPATH=str(cwd))
    p = subprocess.run(
        [str(CHIRP), *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=120
    )
    out = p.stdout + p.stderr
    if log:
        log.write_text(out)
    return p.returncode, out


def csrf_token(html: str) -> str:
    m = re.search(r'name="_csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else ""


def copy_example(name: str, dest: Path) -> Path:
    src = REPO / "examples" / "standalone" / name
    target = dest / name
    shutil.copytree(src, target, ignore=shutil.ignore_patterns("__pycache__", "uploads"))
    return target


def pytest_run(
    paths: list[str], log: Path, cwd: Path = REPO, extra: list[str] | None = None
) -> tuple[int, str]:
    env = dict(os.environ, PYTHON_GIL="0")
    p = subprocess.run(
        [str(PYTHON), "-m", "pytest", "-q", "-p", "no:cacheprovider", *(extra or []), *paths],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    log.write_text(p.stdout + p.stderr)
    dots = "".join(
        line.split()[0] for line in p.stdout.splitlines() if re.match(r"^[.FEsxX]+\s+\[", line)
    )
    return p.returncode, (
        f"{dots.count('.')} passed, {dots.count('F') + dots.count('E')} failed, {dots.count('s')} skipped"
        if dots
        else f"exit {p.returncode}"
    )


# ---------------------------------------------------------------- developer
def persona_developer(rep: Report, port: int) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="verify-chirp-dev-"))
    try:
        code, out = run_cli(["--version"], REPO, rep.out / "version.txt")
        first = out.strip().splitlines()[0] if out.strip() else ""
        rep.check("chirp --version runs", code == 0 and "chirp" in out, first)

        code, out = run_cli(["new", "demo"], tmp, rep.out / "chirp-new.txt")
        demo = tmp / "demo"
        rep.check(
            "chirp new demo scaffolds a project",
            code == 0 and (demo / "app.py").exists(),
            f"exit {code}",
        )

        code, out = run_cli(["routes", "app:app"], demo, rep.out / "routes.txt")
        rep.check(
            "chirp routes lists scaffold routes",
            code == 0 and "/login" in out and "/dashboard" in out,
            f"exit {code}",
        )

        code, out = run_cli(["check", "app:app"], demo, rep.out / "check.txt")
        summary = next(
            (line.strip() for line in out.splitlines() if "No errors" in line), f"exit {code}"
        )
        rep.check(
            "chirp check finds no contract errors in scaffold",
            code == 0 and "No errors" in out,
            summary,
        )

        base = f"http://127.0.0.1:{port}"
        with Server(demo, port, rep.out / "server.log", command="dev"):
            c = Client(base)
            s, h, body, t = c.request("/")
            rep.check("GET / on scaffold dev server", s == 200, f"HTTP {s}, {t * 1000:.0f} ms")
            s, h, body, t = c.request("/dashboard")
            rep.check(
                "anonymous /dashboard redirects to login",
                s == 302 and "/login" in (h.get("location") or ""),
                f"HTTP {s} -> {h.get('location')}",
            )
            s, h, login, t = c.request("/login")
            tok = csrf_token(login)
            rep.check("GET /login renders a CSRF token", s == 200 and bool(tok), f"HTTP {s}")
            s, h, _, t = c.request(
                "/login",
                {
                    "username": "admin",
                    "password": "password",
                    "next": "/dashboard",
                    "_csrf_token": tok,
                },
            )
            rep.check(
                "scaffold login (admin/password) succeeds",
                s == 302 and (h.get("location") or "").endswith("/dashboard"),
                f"HTTP {s} -> {h.get('location')}",
            )
            s, h, _, t = c.request("/dashboard")
            rep.check("signed-in /dashboard renders", s == 200, f"HTTP {s}")
            s, h, body, t = c.request("/definitely-missing")
            (rep.out / "404.html").write_text(body)
            rep.check("unknown route returns 404", s == 404, f"HTTP {s}")

            tpl = demo / "pages" / "login" / "page.html"
            original = tpl.read_text()
            try:
                tpl.write_text(original + "\n{% if broken %}\n")
                time.sleep(2.0)
                s, h, body, t = Client(base).request("/login")
                (rep.out / "template-error.html").write_text(body)
                rep.check(
                    "broken template yields a 5xx developer error (not a silent 200)",
                    s >= 500,
                    f"HTTP {s}",
                )
            finally:
                tpl.write_text(original)
                time.sleep(2.0)
            s, h, body, t = Client(base).request("/login")
            rep.check("restoring the template recovers /login", s == 200, f"HTTP {s}")

        # Browser reload over SSE after a template edit (disposable copy of the search example).
        search = copy_example("search", tmp)
        with Server(search, port, rep.out / "search-dev-server.log", command="dev"):
            sbase = f"http://127.0.0.1:{port}"
            injected = "dev-reload" in Client(sbase).request("/")[2]
            rep.check("chirp dev injects the dev-reload client script", injected, "")
            events = asyncio.run(reload_probe(sbase, search / "templates" / "search.html"))
            (rep.out / "dev-reload.sse").write_text(events)
            names = " ".join(line for line in events.splitlines() if line.startswith("event:"))
            rep.check(
                "template edit pushes a dev-reload SSE event",
                "event: reload" in events,
                names[:160] or "no SSE events (dev-reload endpoint missing?)",
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def reload_probe(base: str, template: Path) -> str:
    proc = await asyncio.create_subprocess_exec(
        "curl",
        "-s",
        "-N",
        "--max-time",
        "12",
        base + "/__chirp__/dev-reload",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await asyncio.sleep(2)
    original = template.read_text()
    template.write_text(original + "\n<!-- verify-chirp reload probe -->\n")
    try:
        await asyncio.sleep(4)
    finally:
        template.write_text(original)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except TimeoutError:
        proc.kill()
        out = b""
    return out.decode("utf-8", "replace")


# ----------------------------------------------------------------- end user
async def persona_end_user(rep: Report, port: int) -> None:
    from playwright.async_api import async_playwright

    tmp = Path(tempfile.mkdtemp(prefix="verify-chirp-user-"))
    try:
        search = copy_example("search", tmp)
        signup = copy_example("signup", tmp)
        port2 = 8776 if port != 8776 else 8775
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            errors: list[str] = []

            def watch(page, label):
                page.on("pageerror", lambda e: errors.append(f"{label} pageerror: {e}"))
                page.on(
                    "console",
                    lambda m: (
                        errors.append(f"{label} console: {m.text}") if m.type == "error" else None
                    ),
                )

            with Server(search, port, rep.out / "search-server.log", command="run"):
                base = f"http://127.0.0.1:{port}"
                ctx = await browser.new_context(viewport={"width": 1280, "height": 800})
                page = await ctx.new_page()
                watch(page, "search")
                resp = await page.goto(base + "/", wait_until="load")
                rep.check(
                    "search page loads",
                    resp is not None and resp.status == 200,
                    f"HTTP {resp.status if resp else '?'}",
                )
                await page.screenshot(path=str(rep.out / "search-initial.png"), full_page=True)
                before = await page.locator("#results").inner_text()
                await page.fill('input[name="q"]', "clean")
                try:
                    await page.wait_for_function(
                        "prev => { const r = document.querySelector('#results'); return r && r.innerText !== prev; }",
                        arg=before,
                        timeout=8000,
                    )
                except Exception as e:
                    rep.notes.append(f"results did not change after typing: {e}")
                after = await page.locator("#results").inner_text()
                focus_ok = await page.evaluate(
                    "document.activeElement && document.activeElement.name === 'q'"
                )
                await page.screenshot(path=str(rep.out / "search-clean.png"), full_page=True)
                (rep.out / "search-results.txt").write_text(
                    f"before:\n{before}\n\nafter:\n{after}\n"
                )
                rep.check(
                    "typing in search updates #results via htmx",
                    "Clean Code" in after and after != before,
                    after.strip().replace("\n", " | ")[:160],
                )
                rep.check("search input keeps focus after swap", bool(focus_ok), "")
                await page.fill('input[name="q"]', "zzzz-no-match")
                try:
                    await page.wait_for_function(
                        "() => { const r = document.querySelector('#results'); return r && !r.innerText.includes('Clean Code'); }",
                        timeout=8000,
                    )
                except Exception as e:
                    rep.notes.append(f"empty state wait failed: {e}")
                empty = await page.locator("#results").inner_text()
                await page.screenshot(path=str(rep.out / "search-empty.png"), full_page=True)
                rep.check(
                    "no-match query shows an empty state",
                    "Clean Code" not in empty and bool(empty.strip()),
                    empty.strip().replace("\n", " | ")[:160],
                )
                await ctx.close()

                ctx = await browser.new_context(java_script_enabled=False)
                page = await ctx.new_page()
                await page.goto(base + "/?q=clean", wait_until="load")
                text = await page.locator("#results").inner_text()
                await page.screenshot(path=str(rep.out / "search-nojs.png"), full_page=True)
                rep.check(
                    "search works without JavaScript (full page)",
                    "Clean Code" in text,
                    text.strip().replace("\n", " | ")[:120],
                )
                await ctx.close()

                c = Client(base)
                s, h, _full, _ = c.request("/?q=clean")
                s2, h2, frag, _ = c.request("/?q=clean", headers={"HX-Request": "true"})
                rep.check(
                    "Page negotiates full page vs htmx fragment",
                    s == 200
                    and s2 == 200
                    and h.get("x-chirp-render-intent") == "full_page"
                    and h2.get("x-chirp-render-intent") == "fragment"
                    and "<html" not in frag.lower(),
                    f"full={h.get('x-chirp-render-intent')} htmx={h2.get('x-chirp-render-intent')}",
                )
                s, h, _body, _ = c.request("/missing", headers={"HX-Request": "true"})
                rep.check(
                    "htmx 404 carries chirp error retarget headers",
                    s == 404 and h.get("hx-retarget") == "#chirp-error",
                    f"HTTP {s} hx-retarget={h.get('hx-retarget')}",
                )

            with Server(signup, port2, rep.out / "signup-server.log", command="run"):
                base = f"http://127.0.0.1:{port2}"
                c = Client(base)
                s, h, form, _ = c.request("/signup")
                cookie = h.get("set-cookie") or ""
                tok = csrf_token(form)
                redacted = "chirp_session=<redacted>;" + ";".join(cookie.split(";")[1:])
                rep.check(
                    "signup sets HttpOnly SameSite=lax session cookie",
                    s == 200
                    and "chirp_session=" in cookie
                    and "httponly" in cookie.lower()
                    and "samesite=lax" in cookie.lower(),
                    redacted,
                )
                s, h, _, _ = c.request(
                    "/signup",
                    {
                        "username": "abc",
                        "email": "a@b.c",
                        "password": "longenough1",
                        "confirm_password": "longenough1",
                    },
                )
                rep.check("POST without CSRF token is rejected", s == 403, f"HTTP {s}")
                s, h, bad, _ = c.request(
                    "/signup",
                    {
                        "username": "ab",
                        "email": "bad",
                        "password": "x",
                        "confirm_password": "y",
                        "_csrf_token": tok,
                    },
                )
                (rep.out / "signup-invalid.html").write_text(bad)
                rep.check(
                    "invalid signup re-renders with field errors (422)",
                    s == 422 and "field-error" in bad,
                    f"HTTP {s}",
                )
                s, h, _, _ = c.request(
                    "/signup",
                    {
                        "username": "alice",
                        "email": "alice@example.com",
                        "password": "correcthorse1",
                        "confirm_password": "correcthorse1",
                        "_csrf_token": tok,
                    },
                )
                rep.check(
                    "valid signup redirects to /welcome",
                    s == 302 and (h.get("location") or "").endswith("/welcome"),
                    f"HTTP {s} -> {h.get('location')}",
                )
                s, h, _, _ = Client(base).request(
                    "/signup", headers={"Cookie": "chirp_session=tampered.value.here"}
                )
                rep.check("tampered session cookie does not crash the app", s == 200, f"HTTP {s}")

                ctx = await browser.new_context(viewport={"width": 390, "height": 844})
                page = await ctx.new_page()
                watch(page, "signup")
                await page.goto(base + "/signup", wait_until="load")
                await page.fill("#username", "ab")
                await page.fill(
                    "#email", "bad@example.com"
                )  # passes the native email check; server still rejects username/password
                await page.fill("#password", "x")
                await page.fill("#confirm_password", "y")
                await page.click('button[type="submit"], input[type="submit"]')
                await page.wait_for_load_state("load")
                with contextlib.suppress(Exception):
                    await page.wait_for_selector(".field-error", timeout=5000)
                n_err = await page.locator(".field-error").count()
                await page.screenshot(
                    path=str(rep.out / "signup-invalid-mobile.png"), full_page=True
                )
                err_text = " | ".join(await page.locator(".field-error").all_inner_texts())
                rep.check(
                    "browser (mobile) shows server validation errors after bad submit",
                    n_err >= 1,
                    f"{n_err} .field-error: {err_text[:140]}",
                )
                await ctx.close()
            await browser.close()
            (rep.out / "console-errors.txt").write_text("\n".join(errors) + "\n")
            # A 422 on the deliberately invalid signup POST is the expected response, and Chromium
            # logs it as a failed resource load. Everything else counts.
            expected = [e for e in errors if "status of 422" in e]
            unexpected = [e for e in errors if e not in expected]
            rep.check(
                "no unexpected browser page/console errors",
                not unexpected,
                f"{len(expected)} expected 422 log(s); "
                + ("; ".join(unexpected)[:200] or "0 unexpected"),
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------- operator
def persona_operator(rep: Report, port: int) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="verify-chirp-ops-"))
    try:
        prod = copy_example("production", tmp)
        with Server(prod, port, rep.out / "production-server.log", command="run"):
            c = Client(f"http://127.0.0.1:{port}")
            _s, h, _body, _t = c.request("/")
            got = {k.lower(): v for k, v in h.items()}
            (rep.out / "headers.json").write_text(json.dumps(got, indent=2) + "\n")
            for name, want in [("x-frame-options", "DENY"), ("x-content-type-options", "nosniff")]:
                rep.check(f"security header {name}", got.get(name) == want, f"{got.get(name)!r}")
            rep.check(
                "security header referrer-policy",
                bool(got.get("referrer-policy")),
                repr(got.get("referrer-policy")),
            )
            csp = got.get("content-security-policy", "")
            rep.check(
                "Content-Security-Policy present with frame-ancestors",
                "frame-ancestors" in csp,
                csp[:160],
            )
            cookie = got.get("set-cookie", "")
            rep.check("session cookie is HttpOnly", "httponly" in cookie.lower(), "")
        code, out = run_cli(["security-check", "app:app"], prod, rep.out / "security-check.txt")
        rep.notes.append(
            f"chirp security-check on examples/standalone/production exited {code}; see security-check.txt"
        )
        code, out = run_cli(["check", "app:app", "--deploy"], prod, rep.out / "check-deploy.txt")
        summary = next(
            (
                line.strip()
                for line in reversed(out.splitlines())
                if "errors" in line and "warning" in line
            ),
            f"exit {code}",
        )
        rep.notes.append(
            f"chirp check --deploy on examples/standalone/production exited {code}: {summary}"
        )
        rc, summary = pytest_run(
            [
                "tests/test_csrf.py",
                "tests/test_sessions.py",
                "tests/test_security_headers.py",
                "tests/test_security_audit.py",
            ],
            rep.out / "security-tests.txt",
        )
        rep.check("security suites (csrf, sessions, headers, audit) pass", rc == 0, summary)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------- downstream
def furatena_ci_fast_tests(furatena: Path) -> list[str]:
    text = (furatena / "Makefile").read_text()
    m = re.search(r"^ci-fast:.*?(?=^[^\s\t#]|\Z)", text, re.S | re.M)
    block = m.group(0) if m else ""
    paths = [
        tok if (tok.endswith(".py") or tok == "tests/stewards") else tok + ".py"
        for tok in re.findall(r"tests/[A-Za-z0-9_/]+", block)
    ]
    return sorted(set(paths))


def persona_downstream(rep: Report, furatena: Path | None) -> None:
    rc, summary = pytest_run(
        [
            "tests/test_public_api_docs.py",
            "tests/test_lazy_imports.py",
            "tests/test_app_public_usage.py",
            "tests/contracts",
        ],
        rep.out / "chirp-contract-tests.txt",
    )
    rep.check("chirp public API + contract suites pass", rc == 0, summary)

    if furatena is None:
        rep.notes.append("Furatena downstream run skipped (no --furatena path given).")
        return
    tmp = Path(tempfile.mkdtemp(prefix="verify-chirp-furatena-"))
    wt = tmp / "furatena"
    env = dict(os.environ, PYTHON_GIL="0")
    try:
        ref = subprocess.run(
            ["git", "-C", str(furatena), "rev-parse", "--short", "origin/main"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        subprocess.run(
            ["git", "-C", str(furatena), "worktree", "add", "--detach", str(wt), "origin/main"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["uv", "sync", "--group", "dev"], cwd=wt, check=True, capture_output=True)
        subprocess.run(
            ["uv", "pip", "install", "--python", ".venv/bin/python", "--no-deps", "-e", str(REPO)],
            cwd=wt,
            check=True,
            capture_output=True,
        )
        where = subprocess.run(
            ["uv", "run", "--no-sync", "python", "-c", "import chirp; print(chirp.__file__)"],
            cwd=wt,
            env=env,
            capture_output=True,
            text=True,
        ).stdout.strip()
        rep.check("Furatena env imports chirp from this checkout", str(REPO) in where, where)
        tests = furatena_ci_fast_tests(wt)
        t0 = time.time()
        p = subprocess.run(
            [
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "-m",
                "not browser",
                *tests,
            ],
            cwd=wt,
            env=env,
            capture_output=True,
            text=True,
            timeout=1800,
        )
        (rep.out / "furatena-ci-fast-tests.txt").write_text(p.stdout + p.stderr)
        dots = "".join(
            line.split()[0] for line in p.stdout.splitlines() if re.match(r"^[.FEsxX]+\s+\[", line)
        )
        rep.check(
            f"Furatena ci-fast pytest ({len(tests)} paths) passes against this chirp",
            p.returncode == 0,
            f"Furatena origin/main {ref}: {dots.count('.')} passed, {dots.count('F') + dots.count('E')} failed, "
            f"{dots.count('s')} skipped, {time.time() - t0:.0f}s",
        )
    finally:
        subprocess.run(
            ["git", "-C", str(furatena), "worktree", "remove", "--force", str(wt)],
            capture_output=True,
        )
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("persona", choices=["developer", "end-user", "operator", "downstream"])
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument(
        "--furatena", type=Path, default=None, help="path to a Furatena checkout (downstream only)"
    )
    ap.add_argument("--run-id", default=dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args()
    defaults = {"developer": 8775, "end-user": 8775, "operator": 8785}
    port = a.port or defaults.get(a.persona, 8775)
    out = a.out or REPO / ".verify-artifacts" / a.persona / a.run_id
    rep = Report(a.persona, out)
    if a.persona == "developer":
        persona_developer(rep, port)
    elif a.persona == "end-user":
        asyncio.run(persona_end_user(rep, port))
    elif a.persona == "operator":
        persona_operator(rep, port)
    else:
        persona_downstream(rep, a.furatena)
    return rep.finish(git_sha())


if __name__ == "__main__":
    sys.exit(main())
