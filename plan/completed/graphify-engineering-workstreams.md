# Chirp engineering workstreams

Design record for the December 5, 2026 source review. The Graphify index at `d74cafbf` covers 405 framework files. The ranking gives precedence to reproduced wrong outputs, then to repeated costs and coupling with observable consequences. The baseline timings below cover two contract rules in isolation.

| Design owner | Assignments | Review boundary |
| --- | --- | --- |
| Runtime | 1. App isolation · 2. Derived signals · 3. Failed freeze | Request, session and application lifetimes and single-owner publication |
| Delivery and performance | 4. Static export · 5. Uploads · 9. Sync benchmark · 10. Highlighting | HTML at the consumer, byte-for-byte request behavior, path actually executed |
| Contracts | 6. Kida analysis · 7. Contract snapshots · 8. Transition queries | Supported engine capabilities, snapshot timing, diagnostic parity |

## Delivery evidence

| Workstream | Behavior verified |
| --- | --- |
| 1. App isolation | Two Apps can reuse signal and translation names. Tests cover handlers, nested rendering, overlapping SSE, Suspense and Stream responses, and session-owned portfolio data. |
| 2. Derived signals | Joined values render 3, 6 and 9 on first paint and successive emits. Tests also cover cold inputs, unequal branch depth, session isolation, failed computations and recovery. |
| 3. Startup publication | A competing freeze or request waits for debug validation. Fresh entry points replay a failure and worker startup stays closed. The designated Alpine page probe can acquire and release resources to validate the real rendered page. |
| 4. Static export | When static and live siblings have identical markup, the named live block receives the placeholder. Exports retain the original page and report an error if the occurrence cannot be established. |
| 5. Uploads | Both orders of raw-body access and multipart parsing replay the original bytes. In a warmed interpreter, a 4 MiB file arriving in 16 KiB chunks with a 64 KiB spool threshold used about 0.36 MB of traced allocations, compared with 12.7 MB before. This measures Chirp parsing, excluding transport buffering. |
| 6. Template analysis | Four contract rules share one Kida compatibility adapter. Tests cover analyzed templates and engines configured without a retained tree. |
| 7. Contract snapshots | Middleware order, plugin checks and severity overrides are captured together. Mutation after capture leaves the active check consistent. |
| 8. Target lookups | The 80-page, 80-target synthetic check retained identical ordered results and fell from 50.92 to 33.49 ms. The check-local index peaked at about 350 KB and is released on return. |
| 9. Benchmark attribution | Measured responses report the worker path that served them. A two-worker smoke run recorded twelve ASGI responses. Tests cover a controlled fused response and millisecond timing. |
| 10. DevTools loading | Importing App leaves Rosettes unloaded. The first highlight request loads it when installed, and the fallback escapes code intact. |

The implementation is covered by the focused suites listed below. Measurements describe their stated fixtures and can vary by machine.

### 1. Bind signal emission and translation to the serving App

Two applications declared the same signal. Posting to A returned 204 and updated B. In a separate probe A began returning B’s translation after B froze. Bind the emitter for return-value negotiation to the App handling the request. Create the configured catalog once per App and bind both handler translations and Kida template translations to it. Keep the standalone catalog initialization path available. Exercise direct rendering and middleware cleanup as well as ordinary requests. [Signal bridge](../../src/chirp/realtime/emit_bridge.py) · [Catalog helpers](../../src/chirp/i18n/__init__.py) · [Compiler](../../src/chirp/app/compiler.py)

Land emitter isolation first. Install the serving App’s binding around dispatch and response draining, and reset its token on every exit. An active App without a registry must give its own missing-emitter diagnostic. Keep the session audience lookup at emission time and use `App.emit` for tracing. For translation, make template helpers close over the App catalog and resolve locale at call time. Bind imported helpers during App-owned execution, including direct rendering. Preserve explicitly configured standalone behavior outside an App and user-supplied template globals.

**Acceptance.** Start two apps in either order, use the same signal and translation key, post to A, then read both pages. Only A’s signal should change and each page should keep its own translation. Include session-scoped signals, an app without signals, explicit standalone catalog initialization, and nested negotiation of a return value. Exercise a direct `App.render()` inside the other App’s request. A single App in the review returned Spanish for `Template` and English for `Stream` on the same Spanish request. Capture locale before middleware teardown and verify overlapping drains. The existing worker-context handoff is process-global. [Worker handoff](../../src/chirp/_internal/invoke.py) · [Streaming capture](../../src/chirp/server/streaming_context.py)

### 2. Recompute derived signals in dependency order

For `twice = 2 × base` and `total = base + twice`, three successive emits rendered 3, 4 and 7. Build one traversal for the affected dependents. Compute a derived value only after its changed predecessors have updated, using the original declaration order for its function arguments. Share the traversal between emit and seed while preserving their publication behavior. [Signal registry](../../src/chirp/realtime/signals.py) · [Signal tests](../../tests/test_signals.py)

Registration already requires every dependency to exist. Registration order therefore gives a valid traversal order for the reachable subgraph. Read inputs immediately before each computation. If one branch fails, prevent a downstream join from combining its stale value with fresh inputs. Keep an independent sibling eligible for recomputation.

**Acceptance.** Render 3, 6 and 9 through an App and verify that one emit produces at most one update per changed derived name. Exercise an unequal-depth diamond, missing inputs, unchanged intermediate values, a failing callback alongside a healthy sibling, two session audiences, local-only publication and quiet seeding. Keep user callbacks outside the registry’s state lock during propagation. A barrier-controlled overlap should exercise the existing free-threaded cache/coalescing contract separately from the single-emit ordering proof.

### 3. Publish readiness only after debug validation succeeds

A debug check that emitted an error made the first `freeze()` exit with code 1. The second call returned success. Separate the state needed to inspect a compiled application from permission to serve it. Preserve the diagnostic snapshot used by debug validation, which currently calls back into freeze while the freeze lock is held. Publish readiness after validation. Keep a replayable failure outcome for later callers without retaining a traceback on the App. [Freeze entry](../../src/chirp/app/__init__.py) · [Compiler](../../src/chirp/app/compiler.py) · [Debug check runner](../../src/chirp/app/diagnostics.py)

The Alpine runtime contract can issue a real GET with a TestClient during debug validation. When an event loop is running it delegates to a new thread. Let this designated probe use the compiled app through an explicitly scoped validation path. Test the rule’s actual diagnostic so an accidentally skipped probe cannot count as success. Use the publication lock to coordinate validation ownership and wake waiting callers. Keep arbitrary callback execution outside the state-update critical section. Store the debug failure’s exit code and raise a fresh `SystemExit` on subsequent attempts. Preserve existing behavior of setup exceptions that occur before validation. [Runtime probe](../../src/chirp/contracts/rules_chirpui_alpine_runtime.py)

**Acceptance.** Hold a failing custom check open with a barrier. A competing freeze or first request must wait and then receive the failure. A later retry must also fail. With a passing check the two callers must share one compiled runtime. Exercise raw HTTP, fused ingress and worker startup after a validation failure. The worker-startup hook ran after failure in the review probe. Verify zero hook or handler calls on failed ingress, while preserving acquired-resource shutdown, consumed-mount behavior, debug-check opt-out and ordinary production startup. [Concurrency tests](../../tests/test_concurrency/test_app_freeze_lifecycle.py)

### 4. Replace live blocks by their render identity during static export

The exporter currently re-renders a block and replaces the first equal string in the page. A static sibling with identical HTML received the placeholder and the real live block remained in the exported page. Use the declared route, template and block name during the export render. Resolve parameterized routes to the concrete URL used by the placeholder. [Exporter](../../src/chirp/freeze.py) · [Static live-block tests](../../tests/test_freeze_live_blocks.py)

Kida 0.12.0’s public `render_with_blocks` selected the correct nested or inherited block in the delivery agent’s probe. It also skipped rendering the overridden body. Search and cross-reference indexes currently consume the original full HTML. Prototype obtaining both an identifiable block position and its actual content from the export render, through layout composition and middleware. Test a link and searchable text that occur only in that block. An empty block must retain its existing diagnostic. A false conditional emitted zero markers, a loop emitted two, and overriding an enclosing block suppressed its child. If the available engine API cannot supply both outputs faithfully, ship detection of ambiguous replacements as the bounded first fix, keep the original HTML and return a freeze error. A precise replacement then depends on a supported block-render hook. [Published export behavior](../../site/content/docs/quality/deployment/freeze-hybrid.md)

**Acceptance.** Put identical HTML into live and static siblings in both orders. Inspect their DOM parents in the exported file. The named live block gets the placeholder and the static sibling retains its bytes. Keep the skeleton, trigger settings, plain export and normal dynamic rendering as controls.

### 5. Bound upload memory while preserving raw body replay

The multipart path currently joins the whole request before passing it to the parser. The asynchronous save operation also copies file data synchronously. Treat saving and parsing as independent changes. Move the blocking save to a worker with well-defined ownership of the file. Feed multipart chunks to one parser and retain a bounded raw-body spool for callers that request the original bytes after parsing. Materialize those bytes when requested. [Request body access](../../src/chirp/http/request.py) · [Multipart parser and upload saving](../../src/chirp/http/forms.py)

Accumulate multipart header names and values until the parser signals the end of each header. Five-byte input chunks fragmented even the name `Content-Disposition` in the delivery probe. Keep the outer request-byte cap and the existing multipart size/part limits at their respective boundaries. Give partial files and replay storage explicit cleanup on parser failure and cancellation.

The audit middleware reads the cached body to record a capped, redacted prefix or a byte count. Let it read the same prefix and length from replay storage without materializing the entire body. Test an unread request as a control. A generated 4 MiB file produced about 12.7 MB peak traced allocations in a chunked ASGI probe, even though its upload file rolled to disk. Record Chirp allocations separately from the server transport’s own buffering. [Audit middleware](../../src/chirp/middleware/audit.py)

**Acceptance.** Exercise `body() → form()`, `form() → body()`, repeated form access, scoped request copies and one-byte splits through a header, UTF-8 filename, file and boundary. After a caught multipart error, an explicit `body()` must still replay the exact raw body subject to the outer limit. A retry must start at the correct offset. Compare saved bytes, limits, cleanup, event-loop progress, URL-encoded input and missing optional parser behavior. Measure peak memory on a file above the spool threshold with the body delivered in chunks. [Form tests](../../tests/test_forms.py)

### 6. Give contract rules one Kida analysis boundary

Four rules read `template._optimized_ast` for macro calls, fragment scope, unreachable blocks and shapes. Identify the specific facts each rule needs and use supported Kida metadata wherever it carries the same evidence. Isolate any remaining engine-version compatibility in one internal adapter. Track coverage for templates the engine can actually analyze. [Kida rules](../../src/chirp/contracts/rules_kida_analysis.py) · [Fragment scope](../../src/chirp/contracts/rules_fragment_scope.py) · [Unreachable blocks](../../src/chirp/contracts/rules_unreachable_blocks.py) · [Shapes](../../src/chirp/contracts/rules_shapecheck.py)

The installed and locked Kida 0.12.0 structure manifest lacks the block-parent and occurrence information these walks need. Kida compiler warnings also differed between cold and disk-cached compilation in the agent’s probe. First consolidate the existing optional read. Retire it after a documented upstream capability is available on Chirp’s supported dependency floor. Keep the current public counters and issues stable, including the `preserve_ast=False` case. Changing the reporting schema requires its own decision.

**Acceptance.** Exercise broken and clean templates from each rule family plus an engine configuration without the relevant analysis data. Compare categories, severity, source location, order and coverage. A dependency-import scan alone cannot detect private attribute reads.

### 7. Capture remaining contract-check registrations together

The checker takes a snapshot and later reads registered middleware, priorities, plugin callbacks, and severity overrides from mutable App state. Capture those inputs when the snapshot is made. Keep the original middleware identity and ordering semantics, plugin registration order, the stable view of template sources, and the final severity adjustment over the combined findings. [Snapshot](../../src/chirp/app/state.py) · [Checker](../../src/chirp/contracts/checker.py)

Start with callbacks and overrides, then capture the registered middleware and its explicit priorities. Keep setup middleware distinct from the compiled chain that also contains built-ins. Mounted apps hoist registrations into the parent with established collision behavior. The built-in skill callback can still consult its source App. Moving that read would require separate mounted-child and deployment semantics. [Mounting](../../src/chirp/app/mount.py) · [Skill callback](../../src/chirp/contracts/rules_skill_contract.py)

**Acceptance.** Capture registration-order tuples and a read-only defensive copy of the overrides. After capture, mutate the original containers in place and verify that the result still reflects the capture, including an originally empty registration. Keep all logical template aliases visible to plugins. A failing plugin must produce its own issue, the next plugin must still run, and overrides must apply to both built-in and plugin findings. Run callbacks outside the registration lock. [Custom checks](../../tests/contracts/test_custom_checks.py) · [Severity overrides](../../tests/contracts/test_severity_overrides.py)

### 8. Index repeated target-to-block lookups

Page-shell and orphan rules scan the transition tuple for each page or target. In a five-run baseline the pair took 0.49, 3.29 and 23.78 ms on square workloads of 20, 40 and 80 pages and targets respectively. Group edges once for these repeated queries and preserve the deterministic order of the compiled program. Compare a check-local index with the cost of retaining lookup structures across the App lifetime. [Program queries](../../src/chirp/app/hypermedia_program.py) · [Page shell](../../src/chirp/contracts/rules_page_shell.py) · [Orphan rule](../../src/chirp/contracts/rules_fragment_targets.py)

**Acceptance.** Start with a check-local index shared by the two rules. Compare baseline and candidate with identical ordered issues. In a disposable 80-page, 80-target prototype, building the index and running both actual rules took 1.20 ms versus 25.34 ms for the existing rules. Both returned the same 81 issues. The index retained about 171 KB, with a 355 KB allocation peak. Those measurements cover the rules in isolation. Measure full check and startup cost on zero-target, rectangular and square workloads. Preserve unresolved edges, original ordering, and exact matches for encoded names containing punctuation, shared prefixes and non-ASCII characters.

### 9. Attribute the sync benchmark to the path that served each request

The sync and fused benchmark labels launch the same worker. The benchmark App’s built-in middleware caused its JSON route to decline fused dispatch. Record actual fused responses and ASGI fallbacks at the worker boundary, correlate those counts to measured workload requests, and give zero-hit runs an accurate result label. Keep host validation and framework asset serving intact. [Benchmark dispatch](../../benchmarks/run.py) · [Benchmark App](../../benchmarks/apps/chirp_app.py) · [Sync handler](../../src/chirp/server/sync_handler.py)

Implement attribution inside the benchmark fixture. Tag a returned raw response on a fused hit and an ASGI `http.response.start` on fallback. Count tags at the load generator, exclude warmup requests, and carry the counts into the recorded result. This works across worker processes. Keep any synthetic fused control clearly identified and retain historical results with their original provenance.

**Acceptance.** Use a known ASGI fallback and a controlled eligible sync callable, assert the response and invocation count, and exclude readiness probes from measurements. Validate the same accounting across child workers. Treat enabling a new production fast path as a separate decision.

### 10. Load Rosettes on the first highlighting request

Importing `App` loaded 18 Rosettes modules in the review environment. Move the optional lookup behind the explicit highlighter operation. Keep the DevTools boot asset lazy and retain escaped fallback output for unsupported languages and missing installations. [DevTools](../../src/chirp/server/devtools/__init__.py) · [Import regressions](../../tests/test_lazy_imports.py)

**Acceptance.** In separate fresh interpreters, import `App`, request highlighted code with Rosettes available, and exercise the fallback with it absent. Assert module presence at each boundary and the returned HTML, including escaping. Measure startup independently from first-use latency.

## Integration order and proof

The highest-priority implementation batch is 1–3. Split signal emission and translation into reviewable patches. Give one worker ownership of shared App/compiler edits, and let the signal-ordering worker own the registry. Land freeze publication before moving the checker inputs in 7. The lookup index in 8 can be measured against either checker revision. Run the new cases against the baseline first so existing passing tests cannot stand in for the reported failure.

From the repository root, run each row with `uv run pytest -q` followed by the listed paths. Add the new paired regression to its matching suite. For performance changes, run the specified experiment on both revisions with matching interpreter, workload, useful output and worker configuration.

| Workstream | Focused existing suites |
| --- | --- |
| 1 | `tests/test_session_signal_dx.py tests/test_i18n.py tests/test_app_render.py tests/test_streamed_render_context.py tests/contracts/test_deploy_nojs_i18n_integration.py` |
| 2 | `tests/test_signals.py tests/test_signal_topic_scoping_e2e.py tests/test_signal_backplane.py tests/contracts/test_signal_audience_snapshot.py` |
| 3 | `tests/test_app/test_freeze.py tests/test_concurrency/test_app_freeze_lifecycle.py tests/test_app/test_lifespan.py tests/test_app/test_worker_lifecycle.py tests/test_mount_app.py tests/contracts/test_chirpui_alpine_runtime_rule.py` |
| 4 | `tests/test_freeze_live_blocks.py tests/test_freeze_static.py tests/test_freeze_xref.py tests/test_freeze_site.py` |
| 5 | `tests/test_forms.py tests/test_request.py tests/test_security_audit.py` |
| 6 | `tests/contracts/test_component.py tests/contracts/test_unreachable_blocks.py tests/contracts/test_fragment_scope.py tests/contracts/test_shapecheck_rule.py tests/contracts/test_kida_analysis.py` |
| 7 | `tests/contracts/test_custom_checks.py tests/contracts/test_severity_overrides.py tests/contracts/test_middleware_priority.py tests/test_mount_app.py` |
| 8 | `tests/test_app/test_hypermedia_program.py tests/contracts/test_fragment_target_orphans.py tests/contracts/test_page_shell.py` |
| 9 | `tests/test_sync_handler.py tests/test_benchmark_comparison.py tests/test_benchmarks_core.py` |
| 10 | `tests/test_lazy_imports.py tests/test_devtools.py tests/test_htmx_debug.py` |

For implementation closeout, run Ruff lint and format checks and Ty on the changed source, the dependency-import check for sibling-package changes, and the full contract suite after integrating 3, 6 and 7. Add a changelog fragment and update the affected public guide where behavior or a documented limitation changes.

**Design verification at `d74cafbf`.** The three design agents inspected source, ran focused controls and reviewed another owner’s assumptions. The coordinator checked all local links and exercised the 39 distinct test files listed above. Across the initial run and a loopback-enabled rerun of the two socket suites, 781 existing tests passed. One optional FastHTML comparison fixture skipped because FastHTML was absent. The new regression cases described above are implementation acceptance criteria.
