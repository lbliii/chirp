# Chirp reference

Checked against Chirp 0.15.3 source. Import names from `chirp` unless noted. PyPI distribution: `bengal-chirp`. Requires Python `>=3.14`. CLI entry point: `chirp`.

## Install extras

| Extra | Packages |
| --- | --- |
| `forms` | `python-multipart` |
| `sessions` | `itsdangerous` |
| `auth` | `argon2-cffi` |
| `testing` | `httpx` |
| `ai` | `httpx` |
| `markdown` | `patitas[syntax]` |
| `config` | `python-dotenv` |
| `redis` | `redis` |
| `passkeys` | `webauthn` |
| `skill` | `cryptography` |
| `data-pg` | in-tree PostgreSQL driver |

```bash
python -m pip install 'bengal-chirp[sessions,forms,auth,testing]'
```

## Application

```python
App(config: AppConfig | None = None, *, db=None, migrations=None, settings=None, kida_env=None)
```

| Method | Signature |
| --- | --- |
| `route` | `route(path, *, methods=None, name=None, referenced=False, template=None, inline=False, query_media_types=None)` |
| `run` | `run(host=None, port=None)` |
| `check` | `check(*, warnings_as_errors=False, coverage=False, deploy=False, profile=None, all_owners=False)` |
| `mount_pages` | `mount_pages(pages_dir=None)` — default `"pages"` |
| `add_middleware` | `add_middleware(middleware, *, priority=0)` |
| `error` | `error(code_or_exception)` decorator |
| `url_for` | `url_for(name, /, **params) -> str` |
| `provide` | `provide(annotation, factory)` |

`App` freezes on first `run()` or ASGI call. Register routes and middleware before that.

## AppConfig

Frozen dataclass. Common fields:

| Field | Default |
| --- | --- |
| `host` | `"127.0.0.1"` |
| `port` | `8000` |
| `debug` | `False` |
| `secret_key` | `""` |
| `template_dir` | `"templates"` |
| `static_dir` | `"static"` |
| `static_url` | `"/static"` |
| `htmx` | `False` |
| `htmx_version` | `"4.0.2"` |
| `workers` | `0` |
| `alpine` | `False` |
| `managed_assets` | `"cdn"` (`"bundle"` serves `/_chirp/assets/`) |

`AppConfig.from_env(prefix="CHIRP_", **overrides) -> AppConfig`

## Request

| Access | Notes |
| --- | --- |
| `request.method`, `request.path`, `request.headers` | Frozen metadata |
| `request.query.get(key, default="")` | First query value |
| `request.path_params` | `dict[str, str]` |
| `request.is_htmx` | `HX-Request` present |
| `await request.form()` | URL-encoded or multipart (`forms` extra) |
| `await request.json()` | JSON body |
| `await request.text()` | UTF-8 body |
| `request.session` | Raises `LookupError` without `SessionMiddleware` |
| `request.user` | `AnonymousUser` when auth is absent |

## Return types

| Type | Constructor | Use |
| --- | --- | --- |
| `Template` | `Template(template_name, /, **context)` | Full page, no fragment negotiation |
| `Page` | `Page(template_name, block_name, *, page_block_name=None, **context)` | Full page or named block |
| `Page.mounted` | `Page.mounted(template_name, /, *, block_name="page_content", page_block_name="page_root", **context)` | Filesystem/app-shell pages |
| `Fragment` | `Fragment(template_name, block_name, /, *, target=None, swap=None, **context)` | One named block |
| `OOB` | `OOB(main, /, *oob_fragments)` | Primary swap plus OOB fragments |
| `ValidationError` | `ValidationError(template_name, block_name, /, *, retarget=None, **context)` | 422 form fragment |
| `MutationResult` / `FormAction` | `MutationResult(redirect, *fragments, trigger=None, status=303)` | htmx fragments or redirect |
| `Action` | `Action(status=204, trigger=None, refresh=False)` | No HTML swap |
| `Redirect` | `Redirect(url, status=302)` | HTTP redirect |
| `hx_redirect` | `hx_redirect(url, *, status=303, body="", headers=None)` | htmx and browser redirect |
| `Response` | `Response(body="", status=200, ...)` then `with_status`, `with_header` | Explicit response |
| `Stream` | `Stream(template_name, /, **context)` | Chunked first paint |
| `TemplateStream` | `TemplateStream(template_name, /, **context)` | Template consumes async iterator |
| `Suspense` | `Suspense(template_name, /, *, defer_map=None, defer_blocks=None, error_block=None, **context)` | Shell, then deferred blocks |
| `EventStream` | `EventStream(generator, event_type=None, heartbeat_interval=15.0, allow_origin=None)` | SSE after load |
| `SSEEvent` | `SSEEvent(data, event=None, id=None, retry=None)` | One SSE event |

A handler may also return `str` (HTML) or `dict` (JSON).

## Forms

```python
await form_from(request, TaskForm)  # dataclass instance or FormBindingError
await form_or_errors(request, TaskForm, "tasks.html", "form")  # instance or ValidationError
form_values(form)  # dict[str, str] for re-display
```

`form_or_errors(request, datacls, template_name, block_name, /, *, retarget=None, **extra_context)`.

## Testing

```python
from chirp.testing import TestClient

async with TestClient(app) as client:
    response = await client.get("/", headers=None, query=None)
    posted = await client.post("/", data={"title": "x"})
```

`response.status`, `response.text`, `response.headers`. `TestClient` drives ASGI directly and needs no extra.

## CLI

| Command | Usage |
| --- | --- |
| `chirp new <name>` | Scaffold. Flags: `--minimal`, `--stream`, `--sse`, `--shell`, `--ai`, `--skill`, `--desktop` |
| `chirp dev <app>` | Dev server with browser reload |
| `chirp run <app>` | Dev or production server |
| `chirp check <app>` | Contract checks. Flags: `--warnings-as-errors`, `--coverage`, `--deploy`, `--json`, `--baseline PATH`, `--include-info`, `--all-owners`, `--profile NAME` |
| `chirp routes <app>` | List routes |
| `chirp inspect <app>` | `--agent-context`, `--json` |
| `chirp diff <app> --base REF` | Contract diff against git |
| `chirp security-check <app>` | OWASP-oriented config audit |
| `chirp freeze <app> <output>` | Static HTML. `--exclude` prefixes |
| `chirp --version` | Version line. `--version --json` is schema `chirp.version/1` |

`chirp dev` / `chirp run` flags: `--host`, `--port`, `--production`, `--workers`, `--metrics`, `--rate-limit`, `--queue`, `--sentry-dsn`.

App import strings look like `app:app`. Set `PYTHONPATH=.` when the project is not installed.

## Docs

- https://lbliii.github.io/chirp/docs/
- https://lbliii.github.io/chirp/docs/reference/cli/
- https://lbliii.github.io/chirp/docs/reference/api/
- https://lbliii.github.io/chirp/docs/about/core-concepts/return-values/
- https://lbliii.github.io/chirp/docs/get-started/installation/
