"""V2 project scaffolding templates (default: auth + dashboard + primitives)."""

V2_APP_PY = """\
import os

from project_paths import ROOT

from chirp import secure_stack

from chirp import App, AppConfig, Redirect, Request, is_safe_url, logout
from chirp.middleware.auth import AuthConfig
from chirp.middleware.security_headers import SecurityHeadersConfig

from models import load_user
from theme import normalize_theme, theme_redirect

_DEFAULT_SECRET = "change-me-before-deploying"
_secret = os.environ.get("CHIRP_SECRET_KEY", _DEFAULT_SECRET)

# Env-driven so the generated app can run in any environment:
#   CHIRP_ENV=production   selects the production security contract track and
#                          makes session cookies Secure (secure="auto").
#   CHIRP_DEBUG=1          enables dev tooling (defaults on outside production).
_env = os.environ.get("CHIRP_ENV", "development")
_debug = os.environ.get("CHIRP_DEBUG", "1" if _env != "production" else "0") not in (
    "0",
    "false",
    "False",
    "",
)

config = AppConfig.from_env(
    htmx=True,
    csp_nonce_enabled=True,
    static_dir=ROOT / "static",
    secret_key=_secret,
    template_dir=ROOT / "pages",
    component_dirs=(ROOT / "templates",),
    env=_env,
    debug=_debug,
)
app = App(config=config)

if config.env != "development" and config.secret_key == _DEFAULT_SECRET:
    msg = (
        "Refusing to start in production with default secret key. "
        "Set CHIRP_SECRET_KEY to a strong random value."
    )
    raise RuntimeError(msg)

for middleware in secure_stack(config, auth=AuthConfig(load_user=load_user), headers=SecurityHeadersConfig(content_security_policy=None)):
    app.add_middleware(middleware)

app.mount_pages(ROOT / "pages")


@app.route("/logout", methods=["POST"])
def do_logout():
    logout()
    return Redirect("/")


@app.route("/theme", methods=["POST"])
async def set_theme(request: Request):
    form = await request.form()
    theme = normalize_theme(form.get("theme"))
    next_url = form.get("next") or "/"
    if not is_safe_url(next_url):
        next_url = "/"
    return theme_redirect(
        next_url,
        theme,
        secure=config.env != "development",
    )


if __name__ == "__main__":
    app.run()
"""


V2_MODELS_PY = """\
import os
from dataclasses import dataclass

from chirp.security.passwords import hash_password, verify_login


@dataclass(frozen=True, slots=True)
class User:
    id: str
    name: str
    password_hash: str
    is_authenticated: bool = True


# The demo identity is local-only. Supply an application-owned user store
# before deploying; never authenticate a built-in account outside development.
USERS: dict[str, User] = {}
if os.environ.get("CHIRP_ENV", "development") == "development":
    USERS["admin"] = User(id="admin", name="Admin", password_hash=hash_password("password"))


async def load_user(user_id: str) -> User | None:
    return USERS.get(user_id)


def verify_user(username: str, password: str) -> User | None:
    user = USERS.get(username)
    # verify_login runs a decoy hash for an unknown user so the unknown-user and
    # wrong-password paths take comparable time (no user-enumeration oracle).
    if verify_login(password, user.password_hash if user else None):
        return user
    return None
"""

V2_LAYOUT_HTML = """\
{# target: body #}
<!DOCTYPE html>
<html lang="en" data-theme="{{ theme }}">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{% block title %}App{% endblock %}</title>
    {# App-owned CSS layers — first paint uses server-rendered data-theme (no inline script). #}
    <link rel="stylesheet" href="/static/css/tokens.css">
    <link rel="stylesheet" href="/static/css/base.css">
    <link rel="stylesheet" href="/static/css/components.css">
    <link rel="stylesheet" href="/static/css/patterns.css">
    <link rel="stylesheet" href="/static/css/pages.css">
    <script src="/static/js/theme.js" defer></script>
</head>
<body>
    {% set user = current_user() %}
    <nav class="app-nav" hx-boost="true" hx-target="#page-root"
         hx-select="#page-root" hx-swap="outerHTML" hx-sync="#page-root:replace">
        <a href="/">Home</a>
        {% if user.is_authenticated %}
        <a href="/dashboard">Dashboard</a>
        <form hx-boost="false" method="post" action="/logout" style="margin:0">
            {{ csrf_field() }}
            <button type="submit">Logout</button>
        </form>
        {% else %}
        <a href="/login">Login</a>
        {% end %}
        <form method="post" action="/theme" class="theme-control" data-theme-control
              hx-boost="false">
            {{ csrf_field() }}
            <input type="hidden" name="next" value="{{ current_path }}">
            <fieldset>
                <legend class="sr-only">Color theme</legend>
                <label><input type="radio" name="theme" value="light"{% if theme == "light" %} checked{% end %}> Light</label>
                <label><input type="radio" name="theme" value="dark"{% if theme == "dark" %} checked{% end %}> Dark</label>
                <label><input type="radio" name="theme" value="system"{% if theme == "system" %} checked{% end %}> System</label>
            </fieldset>
            <button type="submit">Apply theme</button>
        </form>
    </nav>
    <main>{% block content %}{% endblock %}</main>
</body>
</html>
"""


V2_INDEX_PAGE_PY = """\
from chirp import Page


def get() -> Page:
    return Page("page.html", "page_content", page_block_name="page_root")
"""

V2_INDEX_HTML = """\
{% block page_root %}
<div id="page-root">
{% block page_root_inner %}
{% block page_content %}
<h1>Welcome</h1>
<p>Sign in to access the dashboard.</p>
{% end %}
{% end %}
</div>
{% end %}
"""


V2_LOGIN_PAGE_PY = """\
from chirp import Page, Redirect, Request, is_safe_url, login

from models import verify_user


def get(request: Request) -> Page:
    return Page("login/page.html", "page_content", page_block_name="page_root", error="")


async def post(request: Request) -> Page | Redirect:
    form = await request.form()
    username = form.get("username", "")
    password = form.get("password", "")
    user = verify_user(username, password)
    if user:
        login(user)
        next_url = request.query.get("next", "/dashboard")
        return Redirect(next_url if is_safe_url(next_url) else "/dashboard")
    return Page(
        "login/page.html",
        "page_content",
        page_block_name="page_root",
        error="Invalid username or password",
    )
"""

V2_LOGIN_HTML = """\
{% block page_root %}
<div id="page-root">
{% block page_root_inner %}
{% block page_content %}
<h1>Login</h1>
{% if error %}
<p class="error">{{ error }}</p>
{% end %}
<form hx-target="#page-root" hx-select="#page-root" method="post" action="/login">
    {{ csrf_field() }}
    <label for="username">Username</label>
    <input type="text" id="username" name="username" required>
    <label for="password">Password</label>
    <input type="password" id="password" name="password" required>
    <button type="submit">Sign in</button>
</form>
<p><small>Development only: admin / password</small></p>
{% end %}
{% end %}
</div>
{% end %}
"""


V2_DASHBOARD_PAGE_PY = """\
from chirp import Page, get_user, login_required


_GRID_COLUMNS = [{"key": "name", "label": "Name"}, {"key": "role", "label": "Role"}]


@login_required
def get() -> Page:
    return Page(
        "dashboard/page.html",
        "page_content",
        page_block_name="page_root",
        user=get_user(),
        cols=_GRID_COLUMNS,
    )
"""

V2_DASHBOARD_HTML = """\
{% imports %}
{% from "patterns/account_summary.html" import account_summary %}
{% end %}
{% block page_root %}
<div id="page-root">
{% block page_root_inner %}
{% block page_content %}
<h1>Dashboard</h1>
{% call account_summary(user.name, "Administrator") %}
<p>This route page owns the named response block used for full and htmx requests.</p>
{% end %}
{% end %}
{% end %}
</div>
{% end %}
"""

V2_PANEL_COMPONENT_HTML = """\
{# Typed, reusable UI with an accessibility contract and caller-owned content. #}
{% def panel(title: str, heading_id: str) %}
<section class="panel" aria-labelledby="{{ heading_id }}">
    <h2 id="{{ heading_id }}">{{ title }}</h2>
    <div class="panel__body">{% slot %}</div>
</section>
{% end %}
"""

V2_PATTERN_ACCOUNT_SUMMARY_HTML = """\
{# Product vocabulary belongs in patterns; route response blocks do not. #}
{% imports %}
{% from "components/chrome/panel.html" import panel %}
{% end %}
{% def account_summary(user_name: str, role: str) %}
{% call panel("Account summary", "account-summary-title") %}
<p>Welcome, <strong>{{ user_name }}</strong>!</p>
<p><span class="status"><span class="sr-only">Access level:</span> {{ role }}</span></p>
{% end %}
{% end %}
"""


# Kept for backward-compatible imports; default scaffold writes layered CSS instead.
V2_STYLE_CSS = """\
/* Deprecated monolithic stylesheet — prefer static/css layered files. */
"""


V2_CONFTEST_PY = '''\
"""Pytest conftest — add project root to path for app import."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
'''

V2_TEST_APP_PY = """\
\"\"\"Auth flow tests for {name}.\"\"\"

from chirp.testing import TestClient


def _extract_cookie(response, name: str = "chirp_session") -> str | None:
    for hname, hvalue in response.headers:
        if hname == "set-cookie" and hvalue.startswith(f"{{name}}="):
            return hvalue.split(";")[0].partition("=")[2]
    return None


async def test_index_public():
    from app import app
    async with TestClient(app) as client:
        response = await client.get("/")
        assert response.status == 200


async def test_dashboard_requires_login():
    from app import app
    async with TestClient(app) as client:
        response = await client.get("/dashboard")
        assert response.status == 302
        assert "/login" in response.header("location", "")


async def test_login_success():
    from app import app
    async with TestClient(app) as client:
        r1 = await client.get("/login")
        csrf = _extract_csrf_token(r1.text)
        cookie = _extract_cookie(r1)
        assert csrf and cookie
        r = await client.post(
            "/login",
            body=f"username=admin&password=password&_csrf_token={{csrf}}".encode(),
            headers={{
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": f"chirp_session={{cookie}}",
            }},
        )
        assert r.status == 302
        assert "/dashboard" in r.header("location", "")


async def test_login_failure():
    from app import app
    async with TestClient(app) as client:
        r1 = await client.get("/login")
        csrf = _extract_csrf_token(r1.text)
        cookie = _extract_cookie(r1)
        assert csrf and cookie
        r = await client.post(
            "/login",
            body=f"username=admin&password=wrong&_csrf_token={{csrf}}".encode(),
            headers={{
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": f"chirp_session={{cookie}}",
            }},
        )
        assert r.status == 200
        assert "Invalid" in r.text


async def test_login_malformed_form():
    \"\"\"Missing fields follow the async validation path without a server error.\"\"\"
    from app import app
    async with TestClient(app) as client:
        r1 = await client.get("/login")
        csrf = _extract_csrf_token(r1.text)
        cookie = _extract_cookie(r1)
        assert csrf and cookie
        r = await client.post(
            "/login",
            body=f"_csrf_token={{csrf}}".encode(),
            headers={{
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": f"chirp_session={{cookie}}",
            }},
        )
        assert r.status == 200
        assert "Invalid" in r.text


async def test_dashboard_authenticated():
    from app import app
    async with TestClient(app) as client:
        r1 = await client.get("/login")
        csrf = _extract_csrf_token(r1.text)
        cookie1 = _extract_cookie(r1)
        assert csrf and cookie1
        r2 = await client.post(
            "/login",
            body=f"username=admin&password=password&_csrf_token={{csrf}}".encode(),
            headers={{
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": f"chirp_session={{cookie1}}",
            }},
        )
        cookie = _extract_cookie(r2)
        assert cookie
        r3 = await client.get("/dashboard", headers={{"Cookie": f"chirp_session={{cookie}}"}})
        assert r3.status == 200
        assert "Admin" in r3.text


async def test_logout():
    from app import app
    async with TestClient(app) as client:
        r1 = await client.get("/login")
        csrf = _extract_csrf_token(r1.text)
        cookie1 = _extract_cookie(r1)
        assert csrf and cookie1
        r2 = await client.post(
            "/login",
            body=f"username=admin&password=password&_csrf_token={{csrf}}".encode(),
            headers={{
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": f"chirp_session={{cookie1}}",
            }},
        )
        cookie = _extract_cookie(r2)
        assert cookie
        r_dash = await client.get("/dashboard", headers={{"Cookie": f"chirp_session={{cookie}}"}})
        csrf2 = _extract_csrf_token(r_dash.text)
        cookie_dash = _extract_cookie(r_dash) or cookie
        r3 = await client.post(
            "/logout",
            body=f"_csrf_token={{csrf2}}".encode(),
            headers={{
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": f"chirp_session={{cookie_dash}}",
            }},
        )
        assert r3.status == 302
        r4 = await client.get("/dashboard", headers={{"Cookie": _extract_cookie(r3) or ""}})
        assert r4.status == 302


async def test_csrf_required():
    from app import app
    async with TestClient(app) as client:
        r = await client.post(
            "/login",
            body=b"username=admin&password=password",
            headers={{"Content-Type": "application/x-www-form-urlencoded"}},
        )
        assert r.status == 403


def _extract_csrf_token(html: str) -> str | None:
    import re
    m = re.search(r'name="_csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else None
"""
