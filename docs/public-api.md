# Public API

Chirp's blessed import path is `from chirp import ...`. The top-level surface is intentionally
small enough to learn, but wide enough for real apps and extensions.

This page classifies exported names by stability:

- **Stable**: intended for application code. Breaking changes need a changelog fragment and a
  migration note.
- **Provisional**: supported, but still settling. Plugin authors and advanced apps can use these,
  but minor releases may adjust details when the contract improves.
- **Debug / advanced**: exported for diagnostics, tests, and framework-level tooling. Prefer the
  stable return types and app methods for normal app code.
- **Internal**: any module or name not exported from `chirp.__all__` and not
  explicitly listed under **Provisional Submodule APIs**. Importing other
  internal names is allowed in experiments, but it is not a compatibility
  promise.

For the pre-1.0 audit queue, see `docs/plan-1-0-public-surface-audit.md`.

## Stable Core

These are the everyday imports for Chirp apps:

```python
from chirp import App, AppConfig, Page, Fragment, Template
```

| Area | Names |
|------|-------|
| Application | `App`, `AppConfig` |
| HTTP | `Request`, `Response`, `FileResponse`, `JSONResponse`, `Redirect`, `hx_redirect` |
| Return types | `Template`, `InlineTemplate`, `Fragment`, `Page`, `OOB`, `Stream`, `Suspense`, `TemplateStream`, `EventStream`, `SSEEvent`, `ValidationError`, `FormAction`, `MutationResult`, `SignalEmit`, `Action` |
| Middleware | `Middleware`, `Next`, `AnyResponse` (register with `app.add_middleware(mw, *, priority=0)`) |
| Request context | `g`, `get_request` |
| Errors | `ChirpError`, `ConfigurationError`, `HTTPError`, `MethodNotAllowed`, `NotFound`, `PayloadTooLarge` |
| AI (`pip install chirp[ai]`) | `LLM`, `AIError`, `ProviderError`, `ProviderNotInstalledError`, `StructuredOutputError` |
| Tools | `ToolCallEvent`, `ToolDef`, `ToolEventBus`, `ToolRegistry` |
| Forms | `form_from`, `form_or_errors`, `form_values`, `FormBindingError` |
| Auth and security | `get_user`, `current_user`, `login`, `logout`, `login_required`, `requires`, `is_safe_url` |
| Auth and session wiring | `SessionMiddleware`, `SessionConfig`, `SessionSignalMiddleware`, `SessionSignalConfig`, `get_session`, `regenerate_session`, `AuthMiddleware`, `AuthConfig` |
| Markdown | `MarkdownRenderer` |

### Managed htmx versions

<code>AppConfig(htmx=True)</code> selects the managed htmx 4.0.2 bundle.
Chirp injects matching core, <code>htmx-2-compat</code>, and <code>hx-sse</code>
scripts in order. The earlier exact <code>4.0.0-beta5</code> pin remains
available. Unsupported v4 pins fail during freeze. Select <code>htmx_version="2.0.10"</code> for the legacy core and SSE dialect.

Both v4 pins emit a policy before core. Under this policy, 4xx responses swap, broad 5xx responses do not, timeout is
60 seconds, history refetches, OOB is main-first, DELETE data is explicit, and
request queueing uses `hx-sync`. No `AppConfig` field or public policy type is
added.

### Offline managed assets

<code>AppConfig(managed_assets="bundle")</code> serves the pinned htmx, htmx
SSE extension, Alpine, <code>@alpinejs/csp</code>, and Alpine plugin files from
the package at <code>/_chirp/assets/</code> and drops jsDelivr and unpkg from
CSP. Startup fails when a bundled file is missing or its sha256 does not match.
The default <code>managed_assets="cdn"</code> keeps today's script URLs.
<code>htmx_asset_prefix</code> remains the way for an app to host its own copy.
Setting both is a configuration error. <code>CHIRP_MANAGED_ASSETS</code> sets
the field from the environment.

<code>app.check(profile="desktop")</code> and <code>chirp check --profile desktop</code>
report literal external script URLs in templates. The default check does not.

<code>perch run</code> and <code>perch build</code> open and package that app
on macOS. <code>chirp desktop</code> runs the same subcommands. They read
<code>[tool.perch]</code>. <code>entry</code> is the escape hatch for an app
that owns the native window. <code>chirp-desktop</code>,
<code>[tool.chirp-desktop]</code>, and <code>[tool.chirp.desktop]</code> still
work and print a deprecation warning. They will be removed in the next minor
release. <code>python app.py</code> keeps <code>managed_assets="cdn"</code>.

Closing a Perch window drains open SSE streams through
<code>pounce.worker.draining</code> (<code>reason</code> <code>window-closed</code>)
and then runs <code>@app.on_shutdown</code>.
<code>chirp_desktop.lifecycle.closing_reason()</code> is
<code>window-closed</code>, <code>sigterm</code>, or <code>sigint</code> during
that hook. <code>Desktop.on_close_requested</code> can veto the close button
and Cmd-Q. It is desktop-host API, not an <code>App</code> hook. A second
<code>perch run</code> focuses the existing window unless
<code>single-instance = false</code>.

`Response.with_hx_trigger_after_swap()` and
`Response.with_hx_trigger_after_settle()` remain public htmx 2/generic wire
builders with unchanged encoding and merge behavior. Managed htmx 4
rejects those removed headers before send; use rendered target data and the
corresponding per-target settle lifecycle instead. `assert_hx_trigger(...,
after=...)` likewise asserts wire shape, not htmx 4 browser execution.

`EventStream` and `SSEEvent` remain stable public return types. For the exact
managed htmx 4 SSE request, yielded `Fragment`s use unnamed HTML frames;
explicit `Fragment.target` values become validated DOM IDs inside
`<hx-partial>` envelopes, while named `SSEEvent`s remain literal DOM events.
Htmx 2 and generic SSE clients retain their existing wire. `sse_scope()` and
`assert_sse_wired()` select and verify the corresponding client dialect.
`extract_sse_attrs()` includes both connection URL attributes while retaining
its legacy named-swap set as the second return value.

Signal helpers use that same frozen tier without changing their public names:
htmx 2 keeps named `sse-swap` events, while managed htmx 4 uses one
native `hx-sse:connect` and repeated `data-chirp-signal` sinks targeted by an
unnamed `<hx-partial>`. Topic scoping, session audience keys, SSR seeds, and
`signal_bind()`'s no-wrapper contract are unchanged.

### Request notes

The experimental RFC 10008 route keyword is an additive API, but it tightens
previously generic method-token behavior: an existing route registered with
`methods=["QUERY"]` must now add a non-empty `query_media_types=(...)`
declaration or freeze fails with migration guidance. Routes for every other
method are unchanged. QUERY remains provisional and ASGI-only while client and
filesystem ergonomics and stable promotion remain gated. Literal Fetch and
`htmx.ajax()` QUERY wiring is checked statically where the URL, method, and
headers are knowable; CLI routes, autodoc, and the debug route explorer expose
the normalized media ranges. Discovery and response semantics reuse
existing `Response`, `Redirect`, `HTTPError`, and header APIs. Explicit
response caching requires manual `CacheMiddleware(query_key_func=...)`
registration; configuration-managed caching remains GET-only. Chirp adds no
equivalent-resource, redirect, conditional, or Range helper.

`Request.trusted_client_ip` is the blessed accessor for the trusted-proxy-corrected
client IP — use it for rate-limit and audit keying. It returns `client[0]` (falling
back to `"unknown"` when the scope has no client) and **never raises**. It is
fail-closed: it deliberately does not read a raw, client-spoofable `X-Forwarded-For`
header. In production Chirp's ASGI server (pounce) applies the trusted-proxy model
(`AppConfig.trusted_proxies` + `AppConfig.forwarded_for_trusted_hops`) into
`scope["client"]` before the `Request` is built, so `client[0]` is already the
trusted-derived IP; under a non-pounce server that leaves `scope["client"]` as the
raw peer, this is only as trustworthy as that server.

`Request` exposes an <code>htmx</code> namespace that normalizes both supported
htmx request-header generations. <code>target</code> / <code>source</code>
preserve raw metadata; <code>target_id</code>, <code>target_tag</code>,
<code>source_id</code>, and <code>source_tag</code> expose parsed element
identity; <code>request_type</code> is the validated htmx 4
<code>"full"</code> / <code>"partial"</code> value. The flat
<code>htmx_target_*</code>, <code>htmx_source_*</code>, and
<code>htmx_request_type</code> properties delegate to that namespace.
<code>htmx_trigger</code> returns the htmx 2 <code>HX-Trigger</code> id or falls
back to the htmx 4 <code>HX-Source</code> id. <code>htmx_trigger_name</code>
remains a legacy-only value because htmx 4 does not transmit an element
<code>name</code>.

## Provisional Extension Surface

These names are public because extension authors and serious apps need them, but their exact
shape may still evolve before 1.0:

| Area | Names |
|------|-------|
| Contracts | `CheckResult`, `ContractCheck`, `ContractCheckSnapshot`, `ContractIssue`, `Severity`, `ChirpPlugin`, `CHIRP_CAPABILITIES` |
| Suspense internals exposed for templates/checks | `CHIRP_DEFER_PENDING_KEY`, `DEFERRED` |
| HTTP/request helpers | `RequestUrlScope` |
| HTMX details | `HtmxDetails`, `STOP_POLLING` |
| Reactive pages | `ReactiveBus`, `ChangeEvent`, `DependencyIndex`, `BlockRef`, `reactive_stream` |
| Signals (server reactive values) | App methods `app.signal` / `app.derived` / `app.emit`; version-aware template globals signal()/signal_block()/signal_bind() (signal_attrs alias)/signal_connect(); the auto-registered `/_chirp/live` merge stream; private memory/Redis selection through existing `AppConfig.redis_url`; the `app.check()` signal_dead_binding (ERROR) / signal_orphan (INFO) / signal_connect_budget (INFO) / signal_bus_single_worker (env-aware ERROR/WARNING) categories |
| Dynamic template reachability | App method `app.declare_template(template, *, blocks=())`; surrounding name whitespace is normalized, template_declaration errors validate names, and the dead-template check treats only declared templates as reachable |
| Experimental HTTP QUERY | App method `app.route(..., methods=["QUERY"], query_media_types=(...))`; declarations freeze as normalized immutable media ranges and the ASGI path enforces Content-Type, body limits, and response Accept negotiation. Structured `chirp routes` rows expose the ranges, and the public optional `chirp.docs.RouteDoc.query_media_types` field carries the same frozen tuple for autodoc consumers. Manual response-cache experiments use `chirp.cache.key.query_cache_key` with `CacheMiddleware(query_key_func=...)`; configuration-managed caching stays GET-only. |
| Shell actions | `ShellAction`, `ShellActions`, `ShellActionZone`, `ShellMenuItem`, `ShellSubmitSurface`, `ShellActionsRenderer` |
| Hypermedia handoff | `HypermediaHandoff`, `FocusHandoff`, `TitleHandoff`, `AnnouncementHandoff`, `apply_handoff` |
| Cache | `DeferredCache`, `get_cache`, `cache_view` |
| Health probes | `HealthCheck` (register via `app.add_health_check`; auto-mounted `/health` + `/ready`) |
| Secure-by-default stack | `secure_stack` (optional `auth=AuthConfig(...)` and `audit=AuditConfig(...)` legs) |
| Experimental browser-agent forms | `WebMCPForm`; opt in through `FormContract.webmcp`, then render the frozen `webmcp_form_attrs()` and `webmcp_control_attrs()` template globals |

`WebMCPForm` implements only the declarative form vocabulary pinned to WebMCP
proposal commit `0b676d27a08aafd3b4f8a709756eeeab342fd9bd`. It is provisional,
adds no imperative JavaScript registry, and never changes the ordinary form
submission path. Mutation forms cannot enable the toolautosubmit attribute.
The webmcp startup contract category validates the projection and its native
fallback as ERROR-only safety diagnostics. `chirp check --json --coverage` and
contract diffs include declared/compiled projection and parameter counters.
Compatibility is limited to the pinned declarative vocabulary. Chrome 149's
origin trial/local testing flag is experimental; newer select and
`SubmitEvent.agentInvoked`/`respondWith()` behavior is not supported. Mutation
projection never changes server auth, CSRF, validation, or confirmation.

## Provisional Submodule APIs

These advanced integrations are intentionally not re-exported from `chirp`.
Their qualified import paths are supported provisionally:

| Module | Names | Boundary |
|------|-------|----------|
| `chirp.production` | `ProductionProfile`, `Tenant`, `RequestResource` | Opt-in root app assembly. Applications authorize tenant membership and scope their queries. Chirp validates the middleware and route registrations and holds resources until response delivery ends. Guest reads recognize optional identity. Stateless reads always resolve an anonymous tenant and need no sessions extra in a read-only app. |
| `chirp.ext.milo` | `MiloContext`, `MiloContextProvider`, `MiloMCPAppAdapter`, `MiloMCPAppBinding`, `use_milo` | Verifies exact Milo command allowlists, MCP App tool/resource links, and immutable Chirp template/block bindings at freeze; `MiloMCPAppAdapter.render_resource(operation_id)` invokes the bound context provider per read and renders the named block through `Fragment` / `App.render`. |
| `chirp.skill` | `Envelope`, `sign_envelope`, `verify_envelope`, `Skill`, `SkillContractRecord`, `use_skill`, `Manifest`, `assemble_manifest`, `compute_content_digest`, `SkillRegistry`, `mount_skills`, `DEFAULT_DISCOVERY_PATH`, `DEFAULT_INVOCATION_LOG_PATH`, `mount_console`, `DEFAULT_CONSOLE_PATH`, `ReliabilityScore`, `ReliabilityStore`, `EnvKeystore`, `KeyStatus`, `KEY_STATUS_TOOL`, `SecretLeakError`, `assert_no_secret_leak`, `register_key_status_tool` | Signed skill-tool results with Ed25519 sign/verify; negotiate() emits the wire JSON. Tool handlers are wrapped on mount onto the app MCP registry. use_skill registers the skill as a freeze domain (milo register_domain precedent); at app.freeze() the immutable Manifest is finalized with a content_digest over tool schemas + template sources + public key. `@skill.tool(..., scopes=(...))` enforces AuthSpec(scopes=...) via enforce_auth (declare scopes with app.register_scope). SkillRegistry / mount_skills store skills by name, mount each via use_skill onto one aggregated `/mcp`, register a discovery route (default `/skills`) that lists manifests as JSON, and by default bridge `ToolEventBus` into a live invocation-log `EventStream` at `/invocations/live` (`invocation_log_path=None` disables). Console mount adds hypermedia browse + skill detail pages (Page/Fragment) showing manifest, contract summary, and smoke reliability score; the detail live-log hook sse-connects to the invocation log when mounted. EnvKeystore resolves provider keys from env by name (manifest declares names only); `key-status` reports presence without values and runs a leak guard so secrets never enter Envelope/MCP responses — wire into the console via `EnvKeystore.as_key_status_fn()`. Peer dep: optional `chirp[skill]` (`cryptography`). |
| `chirp.skill.smoke` | `CorpusPrompt`, `score_answer`, `run_smoke`, `make_fixture_skill`, `FIXTURE_CORPUS` | Publish-oracle smoke harness: golden NL corpus per tool + faithful-answer scorer (Agentic-COBOL). Refusal / capability-catalog / section-skip answers fail. Not re-exported from top-level `chirp`. |
| `chirp.skill.publish` | `run_publish_gate`, `PublishReceipt`, `StageResult`, `format_publish_receipt` | Publish gate: always runs check + freeze + smoke and emits a pass/fail receipt; any failing stage blocks publish. CLI: `chirp skill publish`. No registry upload. Not re-exported from top-level `chirp`. |
| `chirp.packaging` | `IDENTITY`, `DesktopIdentity`, `collect_bundle`, `BundleInputs`, `BundleRoute`, `user_data_dir` | Perch distribution names and the routes, template directories, and static directory a desktop build reads from an `App`. `IDENTITY` is the single name record for `chirp-perch`. `user_data_dir(bundle_id)` is the per-user data directory (`~/Library/Application Support/<bundle-id>` on macOS) and does not create it. Not re-exported from top-level `chirp`. Importing `chirp` does not load this module. |
Milo 0.4.1 is already a bounded direct Chirp dependency; this adapter does not
add an optional extra. Importing `chirp` or `chirp.ext` does not load the
adapter-side Milo API. Callers attach `MCPAppToolMeta` when registering the
original Milo command, register the matching `ui://` resource themselves, and
then call `use_milo(app, cli, allowlist=(...))`. Chirp verifies public Milo
records at app freeze and publishes only copied, frozen binding metadata. It
does not freeze or mutate the caller-owned Milo CLI or manufacture
request/session state. Resource reads stay caller-owned: the `@cli.ui_resource`
handler should call `adapter.render_resource(operation_id)`, which invokes the
parameterless context provider for that read and renders the bound named block
through Chirp's existing fail-loud `App.render` / `Fragment` surface.

Read `skill.description` to get a frozen `SkillContractRecord`. Its `tools` tuple lists each tool name and its required scopes in registration order. `has_signing_key` records whether a private signing key was supplied. A skill configured with only a public key reports `False`. The public key and content digest fields are empty until the domain finalizes its manifest. Read the property again to see those fields after freeze. An earlier description keeps the values it captured.

`chirp.skill` is the opposite packaging posture: Ed25519 signing needs the
optional `skill` extra (`pip install 'chirp[skill]'`, which pulls
`cryptography`). Importing `chirp` does not load `chirp.skill`, and importing
`chirp.skill` does not load `cryptography` until sign/verify/mount call paths
run. Nothing from this package is re-exported from top-level `chirp`.

The Phase 1 durable-job proof is deliberately **internal**, not a provisional
submodule API. `chirp.data._jobs` and its frozen records may be exercised by
framework tests, but applications receive no compatibility promise for those
names or signatures. Its package-shipped Postgres migration is reviewable
deployment evidence, not an automatic schema or a public executor. There is no
top-level export, `chirp.data` export, `AppConfig` field, handler registry,
poller, or SQLite parity.

## 1.0 Audit Decisions

The 2026-05-03 public-surface audit made one stability correction:
`JSONResponse` is stable. It is an HTTP primitive for narrow progressive-enhancement data islands,
not a parallel REST serialization layer.

Phase 1 AI work (#421/#430, 2026-06-22) promoted the LLM client, AI error types, and tool
registry/event bus to stable after unit tests, OTel spans, and SSE trace-context fixes landed.

Everything else in the provisional table stays provisional for 1.0 unless a focused follow-up
hardens and documents that surface:

| Area | 1.0 Decision | Reason |
|------|--------------|--------|
| Contracts and plugin protocol | Keep provisional | Contract category shape, severity defaults, and extension hooks are still active design space. |
| Suspense sentinels | Keep provisional | They expose render-pipeline internals for templates and checkers. |
| HTMX details and `STOP_POLLING` | Keep provisional | Header parsing and polling semantics need their own public contract before stabilization. |
| Reactive pages | Keep provisional | The free-threaded event story is tested, but the app-author API and examples are still settling. |
| Dynamic template reachability | Keep provisional | The setup declaration is validated and immutable, but registry patterns may broaden before 1.0. |
| Experimental HTTP QUERY | Keep provisional | Explicit ASGI routes now have request/response enforcement, discovery, typed-render proof, opt-in body-aware caching, literal-client startup checks, inspection metadata, a canonical complex-search example, and a tested browser/server/proxy matrix. Client/filesystem ergonomics and stable promotion remain gated. |
| Signals (server reactive values) | Keep provisional | The private memory/Redis data plane ships behind existing `redis_url` (see [`RFC 023`](rfcs/023-private-signal-backplane.md)), with cross-instance and free-threaded proof. No public bus API, custom adapter hook, replay contract, or distributed source leadership is approved. |
| Shell actions | Keep provisional | Applications can supply a renderer while Chirp owns the OOB target. |
| Tool registry/events | **Stabilized (2026-06-22)** | Phase 1 (#421/#430): MCP server surface, event bus, OTel spans, and integration tests meet the stable bar. Protocol `2026-07-28` is the shipped Streamable HTTP core: stateless `/mcp` (per-request `params._meta`, no session), optional `server/discover`, and SEP-2243 routing-header validation (`MCP-Protocol-Version` / `Mcp-Method` / `Mcp-Name`; mismatch → JSON-RPC `HeaderMismatch` `-32020`). |
| LLM + AI errors | **Stabilized (2026-06-22)** | Phase 1 (#421/#430): top-level lazy imports, unit tests, OTel spans; `stream_to_fragments` / `stream_with_sources` remain `chirp.ai` helpers until a follow-up. |
| Phase 2 AI loop (`AgentRun`, `stream_events`, `ConversationStore`, MCP client) | **Provisional (2026-06-22)** | Shipped in #431–#437; documented under `chirp.ai` / `chirp.tools.client`; promote after example refactors and soak time. |
| Cache helpers | Keep provisional | Backend behavior and cache-key semantics need a public contract before stabilization. |

## `chirp.ai` Module Surface

Stream status is imported from `chirp.ai`, not from top-level `chirp`. `LLM`,
`AIError`, and the Phase 1 error types stay on the top-level stable surface.
`StatusEvent`, `StreamWatch`, and `stream_events_to_fragments` are provisional,
alongside the existing Phase 2 loop.

```python
from chirp.ai import LLM, StatusEvent, StreamWatch, stream_events_to_fragments
```

| Name | Purpose |
|------|---------|
| `StatusEvent` | In-progress phase: `queued`, `loading`, `thinking`, or `streaming`. `detail` is a short label. `elapsed_ms` is set only by a `StreamWatch` tick. |
| `StreamWatch` | Optional `stall_seconds` and `tick_seconds` for `LLM.stream_events`. The provider client keeps its configured request timeout. |
| `stream_events_to_fragments` | Renders answer tokens as before. Pass `status_block` to also render status, error, and done fragments. |

`LLM.stream_events` yields `StatusEvent(phase="queued")` before the provider
call, then `phase="streaming"` once, immediately before the first answer
token. OpenAI-compatible providers, including Ollama, also yield
`phase="loading"` when response headers are accepted and `phase="thinking"`
when a delta contains `reasoning_content`, `reasoning` or `thinking`. Each reasoning
delta is also emitted as `TokenEvent(kind="thinking")` for live transcripts; it is
never part of the answer, the saved assistant message, or the
`stream_events_to_fragments` answer text. Answer text is `TokenEvent` with
`kind="content"`. `LLM.stream` still yields only answer strings.
`DoneEvent` and `ErrorEvent` are unchanged. Closing the async generator
stops the local read. It does not cancel the provider. That is issue #939.

`stream_events_to_fragments(..., status_block="status")` puts
`{"phase", "detail", "elapsed_ms"}` in the template context under `status`.
The status fragment's target is the block name, so htmx 2 uses that SSE
event name and htmx 4 addresses `#status`. `ErrorEvent` renders
`phase="error"`. `DoneEvent` renders `phase="done"`. Those two strings are
template values, not `StatusEvent.phase` members. Omit `status_block` and
the helper ignores status and error events, matching earlier callers.

Templates import the macros explicitly. They do not open an SSE connection
and they do not branch on the htmx tier:

```kida
{% from "chirp/status.html" import stream_status, pending_region %}
```

`stream_status` renders one region for `queued` (`Queued`), `loading`
(`Loading` plus `detail` when set), `thinking` (`Thinking` plus `detail`),
`streaming` (`Responding`), `done` (region kept, text cleared), `error`
(`detail`, `role="alert"`), and `cancelled` (`Cancelled`). Nothing in this
release emits `cancelled`. `cancel_url`, when passed, is an ordinary link.
Following it does not cancel the provider until #939 says that URL does.
Omit it until then. `retry_action` and `retry_target`, when both are set,
render a button that re-posts with htmx. There is no new retry route.

`pending_region` is the non-LLM skeleton. Pair it with `Suspense` and
`{% if value is deferred %}`. The region includes `htmx-indicator` and stays
visible so the shell is not blank under htmx's indicator stylesheet.

Pass `clock` to `LLM.stream_events` only to inject a monotonic clock for a
watch. Production code can omit it.

## `chirp.testing` Module Surface

Testing helpers are imported from `chirp.testing`, not from the top-level
`chirp` namespace. `TransitionObservation`, `TransitionCoverage`,
`transition_observation`, and `transition_coverage` are provisional debug/test
evidence helpers. They consume real debug responses, correlate them with opaque
compiled transition IDs, and report only caller-declared coverage expectations;
they do not replace browser behavior tests.

`TestClient.query(path, *, headers=None, body=None, data=None, json=None)` is the
public convenience for experimental HTTP QUERY routes. It accepts exactly one
body source, applies the existing POST form/JSON encodings, and delegates to
the ordinary ASGI `TestClient.request("QUERY", ...)` path. `TestClient` remains
exported from `chirp.testing`; no new top-level `chirp` name is added.

## `chirp.security` Module Surface

A few public helpers live on the `chirp.security` module rather than the top-level
`from chirp import` surface. They are **not** part of the `chirp.__all__` snapshot
(so this listing is maintained by hand), but they are documented-public and stable
for application code.

```python
from chirp.security import (
    hash_password,
    verify_password,
    verify_login,
    verify_and_upgrade,
    needs_rehash,
    resolve_permissions,
)
```

| Name | Signature | Purpose |
|------|-----------|---------|
| `hash_password` | `(password: str) -> str` | Hash a password with argon2id (`chirp[auth]`) or stdlib scrypt fallback; returns a PHC string. |
| `verify_password` | `(password: str, phc_hash: str) -> bool` | Verify against a stored hash; auto-detects the algorithm from the PHC prefix. |
| `verify_login` | `(password: str, phc_hash: str \| None) -> bool` | Login verification that resists user-enumeration timing: an unknown user (`phc_hash is None`) still runs a decoy verify. Pass `None` for "no such user". |
| `verify_and_upgrade` | `(password: str, phc_hash: str, *, upgrade_algorithm: bool = False) -> tuple[bool, str \| None]` | Verify and opportunistically return a fresh hash when the password is correct **and** the stored hash is stale. Forwards `upgrade_algorithm` to `needs_rehash` (scrypt→argon2 opt-in, off by default / storm-safe). `(True, new_hash)` / `(True, None)` / `(False, None)`. Never rehashes a wrong guess — persist `new_hash` in the app repository when non-`None`. |
| `needs_rehash` | `(phc_hash: str, *, upgrade_algorithm: bool = False) -> bool` | Report whether a stored hash is below current cost parameters. The algorithm-upgrade clause (scrypt stale because argon2 is now installed) is gated behind `upgrade_algorithm`, off by default. |
| `resolve_permissions` | `(group_blobs: Iterable[Mapping[str, Any] \| Iterable[str]], *, base: frozenset[str] = frozenset()) -> frozenset[str]` | OR-merge (most-permissive-wins union) a user's group permission blobs into the flat `frozenset` the gate checks. Accepts both flat `Iterable[str]` blobs and nested truthy-leaf `Mapping` blobs (flattened to dotted keys, only truthy leaves). Call it in your own `load_user`; matching stays exact (no dotted-prefix coverage). |

The route-protection helpers (`login_required`, `requires`) and lockout/audit
helpers (`LoginLockout`, `LockoutConfig`, `set_security_event_sink`) are also
exported from `chirp.security`.

## `chirp.middleware` Module Surface

Built-in middleware and their config dataclasses live on the `chirp.middleware`
module rather than the top-level `from chirp import` surface. They are **not**
part of the `chirp.__all__` snapshot (this listing is maintained by hand) but are
documented-public and stable for application code.

```python
from chirp.middleware import (
    AuthRateLimitMiddleware,
    AuthRateLimitConfig,
    RateLimitBackend,
    redis_rate_limit_backend,
)
```

| Name | Purpose |
|------|---------|
| `AuthRateLimitMiddleware` | Keyed rate limiter. Defaults limit the common auth endpoints by `request.trusted_client_ip`; with `key_fn` + open path targeting it limits any route/group (per-user, per-resource, per-tenant). |
| `AuthRateLimitConfig` | Config: `requests`, `window_seconds`, `block_seconds`, `methods`, `paths` (`()` = all routes), `key_header`, `key_fn` (`(Request) -> str \| None`; `None` skips the request), `error_template` / `error_block` (HTML 429 for htmx POSTs), `backend`. |
| `RateLimitBackend` | Protocol for pluggable rate-limit storage (`check_and_update(...)`). Implement it for a custom shared backend. |
| `redis_rate_limit_backend` | `(redis_url, key_prefix="chirp:ratelimit:") -> RateLimitBackend` — Redis sliding-window backend shared across workers (requires `chirp[redis]`). |
| `AuditMiddleware` | Opt-in per-request who/what/when/status audit trail. Emits one `http.request` event per audited request through the existing `emit_security_event` sink (`status_code`/`source_ip`/`user_agent`/`user_id` in `details`). OFF by default; downgrades to metadata-only and never drains the body for `StreamingResponse`/`SSEResponse`/`FileResponse` (`Stream`/`Suspense`/`EventStream`). Source IP from `request.trusted_client_ip` (never a re-parsed `X-Forwarded-For`). |
| `AuditConfig` | Config: `level` (`"none"` default OFF, `"metadata"`, `"request"`, `"request_response"`), `max_body_bytes` (default `4096`), `audited_methods` (default `MUTATING_METHODS`), `redact_keys` (default `("password", "token", "secret", "csrf_token")`, case-insensitive form-key masking), `redact_patterns` (regex masking). Frozen + slotted. |

(The other built-in middleware — `SessionMiddleware`, `CSRFMiddleware`,
`SecurityHeadersMiddleware`, `AuthMiddleware`, `CORSMiddleware`,
`AllowedHostsMiddleware`, `StaticFiles`, `CSPNonceMiddleware`, `HTMLInject` — are
also `chirp.middleware` exports.)

## Declared Alpine islands

Use the optional `chirp.ext.alpine_islands` extension for a small interactive
region on a server-rendered page. Plume mounts the extension for pages with
`@islands`. In a Chirp app, register the declarations before serving requests.

```python
from chirp import App, AppConfig
from chirp.ext.alpine_islands import AlpineIslands, IslandSpec

app = App(AppConfig(alpine=True, managed_assets="bundle"))
counter = IslandSpec("counter", {
    "fields": {"n": ["int", 0, 3]},
    "init": {"n": 0},
    "handlers": {"h0": {"do": "increment", "field": "n"}},
    "keep": "tab",
})
app.mount("/", AlpineIslands([counter]))
```

Use the generated component and handler names in the page template.

```html
<div x-data="plume_counter">
  <button type="button" x-on:click="h0">Add</button>
  <output x-text="n">0</output>
</div>
```

The count stops at three. Reload the tab to restore it. Omit `keep` to
start fresh on reload. Declarations are visible in a shared script, so
keep secrets and user-specific data out of them. Chirp injects this script
into full pages before Alpine initializes. Fragments reuse the page runtime.
Invalid declarations raise `IslandSpecError`. Run `app.check()` to catch
a missing `alpine=True` setting.

## Middleware Ordering

`app.add_middleware(middleware, *, priority=0)` registers a middleware in the
request pipeline. The optional keyword-only `priority` makes the resolved order
explicit and independent of registration order: at freeze the user middleware is
stably sorted by `(priority, registration_order)`, and **lower priority runs
outermost** (it wraps the higher-priority middleware). The default `priority=0`
keeps registration order, so existing apps are byte-identical. Built-in
middleware stays positionally pinned around the user chain. A `priority` that
places CSRF middleware outside session middleware still raises a configuration
error at freeze, and `app.check()` reports the resolved chain under the INFO
`middleware_chain` diagnostic category (see the contract categories reference).

## Debug And Advanced

These are exported so debugging, tests, and framework tooling can inspect how Chirp resolved a
request. They are not the first tool for application code:

| Area | Names |
|------|-------|
| Render planning | `RenderPlan`, `get_render_plan`, `ViewRef`, `RegionUpdate` |
| Composition | `PageComposition` |
| Navigation swaps | `SwapResolution`, `resolve_navigation_swap` |

## Change Rules

- Adding a top-level name requires updating `chirp.__all__`, the lazy import registry, the
  stability classification, tests, and this page.
- Removing or renaming a stable name requires a deprecation period and migration note.
- Provisional names can change faster, but changes still need a changelog fragment.
- New return types, `AppConfig` fields, mandatory dependencies, and render-pipeline API changes
  need design review before implementation.
