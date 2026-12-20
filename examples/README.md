# Chirp Examples

[Run a two-file search page](https://lbliii.github.io/chirp/docs/get-started/search/)
with the published package, or [run a standalone app](#running-examples)
from this checkout. Each example owns its templates.

## Learning path

| Try | Watch for |
| --- | --- |
| [Hello](standalone/hello/) | A route that returns HTML |
| [Book search](standalone/search/) | Open a link, then type to replace only the results |
| [Contacts](standalone/contacts/) | Undo a save while another row keeps its draft |
| [Kanban](standalone/kanban/) | Forms, authentication, multiple updates and server-sent events |

[Browse all examples](standalone/README.md). For persistent navigation, generate `chirp new project --shell`.

### AI curious

To stream tokens, start with the simulated reply.

| Step | Example | Teaches |
|------|---------|---------|
| **Start** | [`standalone/llm_minimal`](standalone/llm_minimal/) | Simulated token streaming, `TemplateStream` vs `EventStream`, optional Ollama (`bengal-chirp[ai]`) |
| **Next** | [`standalone/ollama`](standalone/ollama/) | Real local LLM, `AgentRun`, `@app.tool()`, live tool-call activity over SSE |

Streaming good-first issues (#454 and similar) should also:

- keep `app.check()` / `chirp check` free of ERROR-severity issues
- pair `TemplateStream` with plain form POST (full page), not `hx-target` swaps
- pair `EventStream` with `Fragment` scaffolding and parametric `sse-connect`
- test htmx paths with `HX-Request` when forms use `hx-*`
- add `@pytest.mark.issue(N)` acceptance coverage when closing an issue

## htmx versions in the examples

The standard standalone examples that use htmx load Chirp’s managed 4.0.2
bundle with `htmx=True`. For native SSE wiring, start with
[Live Feed](standalone/sse/) or [SSE Reconnect](standalone/sse_reconnect/).
[Weather Dashboard](standalone/dashboard/),
[Live Sales Dashboard](standalone/dashboard_live/), and
[Hacker News](standalone/hackernews/) show targeted updates.
[Tools](standalone/tools/), [Tool HITL](standalone/tools_hitl/),
[Orrery](standalone/orrery/), and [LLM Minimal](standalone/llm_minimal/)
use the same runtime for live activity, approvals, or streamed replies.
[Pokédex](standalone/pokedex/) and [Returns Gallery](standalone/returns_gallery/)
show navigation, forms, and swaps. The
[rollout checks](../docs/htmx4-rollout.md#standalone-migration-checks) cover
more managed examples.

[DevTools](standalone/devtools_htmx4/) checks the managed default alongside
explicit htmx 2.0.10 and beta5 fixtures. The
[managed counter](standalone/htmx_managed/) also ships a runnable 2.0.10
rollback app.

## Running Examples

From the repository root with Python 3.14 and uv, run

```bash
uv run --group dev python examples/standalone/contacts/app.py
```

Open [Contacts](http://127.0.0.1:8000/). To run another app, replace `contacts`
with its directory name and check its README for extras.

## Notes

- `examples/AUDIT.md` remains a shared cross-example document.
- `examples/conftest.py` remains shared so example tests can still reuse common fixtures.
- `examples/__init__.py` remains at the root because the examples tree is still treated as one test/import surface.

## Patterns

Lessons from building these examples — things that aren't bugs but require
intentional decisions from the developer.

### Mark third-party HTML with `| safe`

Keep autoescaping on for comments, API responses and Markdown from users.
Only mark HTML safe after you have sanitized it for the destination. The
optional `reason` records that decision. It does no sanitizing itself.

```html
<div class="comment-text">{{ comment.text }}</div>
<div class="comment-text">{{ sanitized_html | safe(reason="filtered through the app HTML allowlist") }}</div>
```

### Use a unique ID for your htmx swap target

When chirp swaps fragments into the page, the `hx-target` selector must resolve
to exactly one element. A class like `.container` is a layout utility that may
appear in headers, footers, and sidebars. Use a unique ID instead:

```html
{# Bad: ambiguous — multiple .container elements on the page #}
<a hx-get="/story/1" hx-target=".container">...</a>

{# Good: one unambiguous target #}
<div id="main" class="container">...</div>
<a hx-get="/story/1" hx-target="#main">...</a>
```

This also matters for View Transitions — `view-transition-name` must be unique
per page. Applying it to a class that matches multiple elements triggers a
browser warning and breaks the transition animation.

Set `view-transition-name` in your application stylesheet on the one element that changes during navigation.

**OOB + View Transitions**: If `#main` (or similar) is a parent of elements
that receive OOB swaps (e.g. `hx-swap-oob`), three things can go wrong:

1. **`hx-target` inheritance.** With the htmx 2 SSE extension, isolate the
   connection from a shell’s target via `hx-disinherit="hx-target hx-swap"`.
   With the managed htmx 4 client, set the connection’s target explicitly and
   place the sink beside the source so appended markup cannot inherit the
   connection.

2. **`view-transition-name` on the parent** — triggers full-page transition
   when OOB updates arrive. Scope it to elements that change only on full
   navigation (e.g. `.story-detail`), not on parents of OOB targets.

3. **`transition:true` on the swap target** — htmx wraps swaps in the View
   Transitions API. OOB swaps to children can trigger this and cause the
   whole content area to flicker/disappear. Put `transition:true` only on
   the links that trigger full navigation, not on the container (`#main`).

ID-based targeting is faster for the browser, unambiguous for htmx, and
compatible with the CSS view-transition-name uniqueness requirement.

## Running Tests

Each example has a `test_app.py` that verifies it works through the ASGI pipeline
using chirp's `TestClient`. No HTTP server required.

```bash
# All examples
pytest examples/

# One standalone example
pytest examples/standalone/hello/

```

## What Each Example Exercises

The table below is generated from [`inventory.toml`](inventory.toml). It is the
authoritative catalog for lane, support status, learning tier, required extras,
network access, capabilities, README coverage, and test entrypoints. Run
`python -m examples.inventory` after editing the manifest.

- **canonical** examples are recommended reference implementations for their
  capability set.
- **supporting** examples are maintained, focused demonstrations rather than the
  default learning path.
- **experimental** examples prove provisional or advanced patterns and should
  not be treated as framework defaults.

`Network` describes the runnable app: `none` is offline, `optional` has an
offline default with an opt-in integration, and `required` needs an external or
local service. `Extras` names installable `bengal-chirp[...]` extras and is
checked against `pyproject.toml`. A missing README is recorded explicitly so it
cannot disappear from the catalog while its documentation debt remains visible.

<!-- example-inventory:catalog:start -->
| Example | Lane | Status | Tier | Extras | Network | Capabilities | README | Tests |
| --- | --- | --- | :---: | --- | --- | --- | :---: | --- |
| [`standalone/accessibility`](standalone/accessibility/) | standalone | supporting | 2 | — | none | `accessibility`, `forms`, `validation` | yes | [`accessibility`](../examples/standalone/accessibility) |
| [`standalone/api`](standalone/api/) | standalone | supporting | 1 | — | none | `api`, `middleware`, `routing` | yes | [`api`](../examples/standalone/api) |
| [`standalone/auth`](standalone/auth/) | standalone | canonical | 2 | `auth`, `sessions` | none | `auth`, `forms`, `pages`, `security`, `sessions` | yes | [`auth`](../examples/standalone/auth) |
| [`standalone/chat`](standalone/chat/) | standalone | supporting | 2 | `sessions` | none | `fragments`, `sessions`, `sse` | yes | [`chat`](../examples/standalone/chat) |
| [`standalone/contacts`](standalone/contacts/) | standalone | canonical | 1 | — | none | `forms`, `fragments`, `mutations`, `oob`, `pages`, `validation` | yes | [`contacts`](../examples/standalone/contacts) |
| [`standalone/custom_middleware`](standalone/custom_middleware/) | standalone | supporting | 2 | — | none | `middleware`, `routing` | yes | [`custom_middleware`](../examples/standalone/custom_middleware) |
| [`standalone/dashboard`](standalone/dashboard/) | standalone | supporting | 2 | — | none | `fragments`, `sse`, `suspense` | yes | [`dashboard`](../examples/standalone/dashboard) |
| [`standalone/dashboard_live`](standalone/dashboard_live/) | standalone | supporting | 3 | — | none | `data`, `fragments`, `sse`, `suspense` | yes | [`dashboard_live`](../examples/standalone/dashboard_live) |
| [`standalone/devtools_htmx4`](standalone/devtools_htmx4/) | standalone | supporting | 2 | — | required | `contracts`, `fragments`, `islands`, `oob`, `view-transitions` | yes | [`devtools_htmx4`](../examples/standalone/devtools_htmx4) |
| [`standalone/docs_site`](standalone/docs_site/) | standalone | canonical | 2 | `markdown` | none | `docs`, `routing`, `tools` | missing | [`docs_site`](../examples/standalone/docs_site) |
| [`standalone/form_get`](standalone/form_get/) | standalone | supporting | 1 | — | none | `forms`, `routing` | yes | [`form_get`](../examples/standalone/form_get) |
| [`standalone/freeze_site`](standalone/freeze_site/) | standalone | canonical | 2 | `markdown` | none | `docs`, `freeze`, `pages` | missing | [`freeze_site`](../examples/standalone/freeze_site) |
| [`standalone/hackernews`](standalone/hackernews/) | standalone | supporting | 3 | `testing` | required | `fragments`, `sse`, `view-transitions` | yes | [`hackernews`](../examples/standalone/hackernews) |
| [`standalone/hello`](standalone/hello/) | standalone | canonical | 1 | — | none | `routing` | yes | [`hello`](../examples/standalone/hello) |
| [`standalone/htmx_managed`](standalone/htmx_managed/) | standalone | experimental | 2 | — | none | `contracts`, `fragments` | yes | [`htmx_managed`](../examples/standalone/htmx_managed) |
| [`standalone/islands`](standalone/islands/) | standalone | supporting | 2 | — | none | `islands` | yes | [`islands`](../examples/standalone/islands) |
| [`standalone/islands_swap`](standalone/islands_swap/) | standalone | experimental | 2 | — | none | `fragments`, `islands` | yes | [`islands_swap`](../examples/standalone/islands_swap) |
| [`standalone/kanban`](standalone/kanban/) | standalone | canonical | 3 | `auth`, `sessions` | none | `auth`, `csrf`, `forms`, `fragments`, `oob`, `sessions`, `sse`, `validation` | yes | [`kanban`](../examples/standalone/kanban) |
| [`standalone/llm_minimal`](standalone/llm_minimal/) | standalone | canonical | 1 | — | optional | `ai`, `fragments`, `sse`, `streaming` | yes | [`llm_minimal`](../examples/standalone/llm_minimal) |
| [`standalone/llm_streaming_kida`](standalone/llm_streaming_kida/) | standalone | supporting | 2 | — | optional | `ai`, `streaming` | yes | [`llm_streaming_kida`](../examples/standalone/llm_streaming_kida) |
| [`standalone/milo_mcp_apps`](standalone/milo_mcp_apps/) | standalone | experimental | 3 | — | none | `contracts`, `pages`, `tools` | yes | [`milo_mcp_apps`](../examples/standalone/milo_mcp_apps) |
| [`standalone/mutation_result`](standalone/mutation_result/) | standalone | supporting | 2 | — | none | `fragments`, `mutations`, `pages` | yes | [`mutation_result`](../examples/standalone/mutation_result) |
| [`standalone/nojs_floor`](standalone/nojs_floor/) | standalone | canonical | 2 | — | none | `forms`, `fragments`, `mutations`, `no-js`, `pages`, `validation` | yes | [`nojs_floor`](../examples/standalone/nojs_floor) |
| [`standalone/ollama`](standalone/ollama/) | standalone | canonical | 3 | `ai`, `markdown` | required | `ai`, `fragments`, `sse`, `streaming`, `tools` | yes | [`ollama`](../examples/standalone/ollama) |
| [`standalone/oob_layout_chain`](standalone/oob_layout_chain/) | standalone | experimental | 3 | — | none | `contracts`, `oob`, `pages` | yes | [`oob_layout_chain`](../examples/standalone/oob_layout_chain) |
| [`standalone/optimistic_apply`](standalone/optimistic_apply/) | standalone | experimental | 3 | — | none | `fragments`, `islands`, `mutations` | yes | [`optimistic_apply`](../examples/standalone/optimistic_apply) |
| [`standalone/orrery`](standalone/orrery/) | standalone | canonical | 3 | `sessions`, `skill` | none | `contracts`, `csrf`, `fragments`, `pages`, `security`, `sessions`, `sse`, `tools` | yes | [`orrery`](../examples/standalone/orrery) |
| [`standalone/passkeys_minimal`](standalone/passkeys_minimal/) | standalone | supporting | 3 | `auth`, `passkeys`, `sessions` | none | `auth`, `csrf`, `forms`, `passkeys`, `security`, `sessions` | yes | [`passkeys_minimal`](../examples/standalone/passkeys_minimal) |
| [`standalone/pokedex`](standalone/pokedex/) | standalone | supporting | 2 | — | none | `api`, `data`, `middleware`, `pages` | yes | [`pokedex`](../examples/standalone/pokedex) |
| [`standalone/production`](standalone/production/) | standalone | canonical | 3 | `sessions` | none | `csrf`, `forms`, `security`, `sessions` | yes | [`production`](../examples/standalone/production) |
| [`standalone/query_search`](standalone/query_search/) | standalone | canonical | 3 | — | optional | `forms`, `fragments`, `no-js`, `pages`, `query`, `routing`, `validation` | yes | [`query_search`](../examples/standalone/query_search) |
| [`standalone/reactive_tasks`](standalone/reactive_tasks/) | standalone | canonical | 3 | — | none | `fragments`, `reactive`, `sse`, `validation` | yes | [`reactive_tasks`](../examples/standalone/reactive_tasks) |
| [`standalone/returns_gallery`](standalone/returns_gallery/) | standalone | canonical | 2 | — | none | `fragments`, `mutations`, `oob`, `pages`, `sse`, `streaming`, `suspense`, `validation` | yes | [`returns_gallery`](../examples/standalone/returns_gallery) |
| [`standalone/search`](standalone/search/) | standalone | supporting | 1 | — | none | `forms`, `pages`, `routing` | yes | [`search`](../examples/standalone/search) |
| [`standalone/shapes_workspaces`](standalone/shapes_workspaces/) | standalone | experimental | 3 | — | none | `contracts`, `data`, `forms`, `pages` | yes | [`shapes_workspaces`](../examples/standalone/shapes_workspaces) |
| [`standalone/signup`](standalone/signup/) | standalone | supporting | 2 | `sessions` | none | `csrf`, `forms`, `sessions`, `validation` | yes | [`signup`](../examples/standalone/signup) |
| [`standalone/sse`](standalone/sse/) | standalone | canonical | 2 | — | none | `fragments`, `sse` | yes | [`sse`](../examples/standalone/sse) |
| [`standalone/sse_reconnect`](standalone/sse_reconnect/) | standalone | supporting | 3 | — | none | `fragments`, `sse` | yes | [`sse_reconnect`](../examples/standalone/sse_reconnect) |
| [`standalone/static_site`](standalone/static_site/) | standalone | supporting | 2 | — | none | `sse`, `static-files` | yes | [`static_site`](../examples/standalone/static_site) |
| [`standalone/streaming`](standalone/streaming/) | standalone | canonical | 2 | — | none | `streaming` | yes | [`streaming`](../examples/standalone/streaming) |
| [`standalone/survey`](standalone/survey/) | standalone | supporting | 2 | — | none | `forms`, `validation` | yes | [`survey`](../examples/standalone/survey) |
| [`standalone/suspense_dashboard`](standalone/suspense_dashboard/) | standalone | supporting | 2 | — | none | `suspense` | yes | [`suspense_dashboard`](../examples/standalone/suspense_dashboard) |
| [`standalone/theming`](standalone/theming/) | standalone | supporting | 1 | — | none | `pages` | yes | [`theming`](../examples/standalone/theming) |
| [`standalone/todo`](standalone/todo/) | standalone | canonical | 2 | `sessions` | none | `csrf`, `data`, `forms`, `fragments`, `mutations`, `no-js`, `pages`, `security`, `sessions`, `validation` | yes | [`todo`](../examples/standalone/todo) |
| [`standalone/tools`](standalone/tools/) | standalone | supporting | 2 | — | none | `fragments`, `sse`, `tools` | yes | [`tools`](../examples/standalone/tools) |
| [`standalone/tools_hitl`](standalone/tools_hitl/) | standalone | experimental | 3 | `ai`, `sessions` | none | `ai`, `csrf`, `fragments`, `sessions`, `sse`, `tools` | yes | [`tools_hitl`](../examples/standalone/tools_hitl) |
| [`standalone/upload`](standalone/upload/) | standalone | supporting | 2 | `forms`, `sessions` | none | `csrf`, `forms`, `sessions`, `uploads`, `validation` | yes | [`upload`](../examples/standalone/upload) |
| [`standalone/webmcp_form`](standalone/webmcp_form/) | standalone | experimental | 2 | `sessions` | none | `csrf`, `forms`, `fragments`, `mutations`, `sessions`, `validation`, `webmcp` | yes | [`webmcp_form`](../examples/standalone/webmcp_form) |
| [`standalone/wizard`](standalone/wizard/) | standalone | supporting | 2 | `sessions` | none | `forms`, `pages`, `sessions`, `validation` | yes | [`wizard`](../examples/standalone/wizard) |
<!-- example-inventory:catalog:end -->
