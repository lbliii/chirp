# Shipping htmx 4 in Chirp

`AppConfig(htmx=True)` selects the exact htmx 4.0.2 bundle. Managed injection stays opt-in. Generated applications that use managed htmx inherit the same default.

## Provision one browser runtime

At freeze time the exact pin selects core, the htmx 2 compatibility extension, and the native SSE extension from one package release. On 4.0.2 the end-of-body core script executes during parsing. Both extensions run before DOMContentLoaded, when core first processes the page. The existing `4-preview` marker identifies the integration on both 4.0.2 and beta5. The version marker distinguishes the two. Keep the beta5 opt-in for applications that still use its SSE lifecycle names. Applications serving a marked, self-hosted 2.x core must explicitly select `htmx_version="2.0.10"` before upgrading.

A self-hosted layout has one authority for the version, its marked core script. Check its policy and both companion scripts against that core. Select the version in AppConfig as well when using typed v4 SSE. In a managed application, a manual core marker suppresses all injected scripts, so a manual bundle must also agree with the configured version. For both paths, exercise a complete stable bundle and then change just one extension or the policy to beta5. A mismatch must surface in diagnostics.

## Prove what the browser sees

| Journey | Observable result | Control |
| --- | --- | --- |
| Load a managed page and click a fragment action | The browser loads exactly one matching bundle. The action replaces its target and the surrounding shell keeps its identity. | Unsupported v4 pins fail during freeze. An application selecting 2.0.10 gets its existing core. |
| Receive a live update | A rendered block reaches its target. The app can observe the SSE connection opening and closing through Chirp's lifecycle bridge. | A beta5 application still uses beta5 lifecycle events. A named SSE message remains an event. |
| Submit the Ollama example's streaming form | The POST streams the submitted message and assistant output into the transcript. No second GET starts that completion. | A second draft typed while tokens arrive retains its value, focus, and selection. Non-streaming mode still completes and a blank submission starts no model work. |
| Edit two Contacts rows | Validation and save replace the first row. Undo restores its previous server value. The second input keeps its draft and selection. | A stale or previously used Undo leaves the newer value intact. |
| Edit the shared Reactive Tasks board in two tabs | The author’s response updates its list once. The other tab receives the updated blocks over one SSE connection and keeps its draft and selection. | Closing a tab updates the remaining viewer count. |
| Resume the deploy feed after event 2 | The browser sends `Last-Event-ID: 2` and appends events 3–5 once, in order. | The last event closes the stream without another retry. |
| Reload the counter widget | The outgoing island releases its click handler. The replacement mounts once and increments once per click. | A second reload repeats the same lifecycle. |
| Add, toggle, and delete a task | The list and count update in place while the surrounding page stays mounted. | With JavaScript disabled, adding a task submits a native form and follows its redirect. |
| Filter and sort the book catalog, then go Back | The URL, text input, genre, sort order, and results agree after Back and Forward. | A copied URL opens the same search in a fresh tab. |
| Submit invalid checkout details, correct them, and navigate through Shipping and Review | Validation keeps entered values visible, and the progress indicator follows the displayed step. | Revisiting an old Review entry shows Personal Info or Shipping at its own URL when the current session is incomplete. Native submissions also display validation errors. |
| Move a card while an adjacent card has an unsaved edit | The source and destination counts update while the editor keeps its draft and selection. Adding a task updates the board total immediately. | Cancel restores only its card. The active filter also applies to incoming live updates. |
| Send messages between two signed-in browsers | Each message appears once in order, and the empty-room prompt disappears on the first message. | If a sender types while the response is in flight, that new draft survives. The receiving user keeps their draft and selection. |
| Add, toggle, and delete a persisted todo | Each mutation carries its CSRF token under the example’s content security policy. Whitespace-only text shows an inline error and preserves the existing list. | With JavaScript disabled, a successful Add follows a 303 redirect and survives a reload. |
| Load the dashboard with its three data sources held independently | On Pounce, the shell paints with placeholders, then each independent card fills when its own data arrives. | A panel that needs multiple values waits for all of them. Templates with opaque dependencies and non-asyncio backends keep the batched behavior. |
| Generate an SSE app with the default configuration | Its layout, SSE attributes, and emitted stream agree with the configured pin. | Set its managed pin to 2.0.10 and exercise its legacy SSE dialect. |

Use HTTP assertions for negotiation and browser assertions for mutations, focus, and request count. Offline browser tests should load hash-verified bytes for the selected release. Mock the model service to make chat tests deterministic.

## Standalone migration checks

These comparisons use local Chromium and Pounce with hash-verified htmx assets.
The before checks used the standalone examples at `23d1e118` with htmx 2.0.10.
The linked smoke tests exercise the migrated public routes with htmx 4.0.2.

| Example | Before | Managed htmx 4.0.2 |
| --- | --- | --- |
| [Weather Dashboard](../examples/standalone/dashboard/test_browser_smoke.py) | Successive readings updated their cards and the summary through legacy OOB events. | Native partial targets replace the same card and summary. An unrelated card keeps its DOM node, and closing the page cancels the one stream. |
| [Live Sales Dashboard](../examples/standalone/dashboard_live/test_browser_smoke.py) | A new SQLite order changed the metrics while the displayed order table stayed stale. | The order panel shows the latest ten orders, newest first. Both new transactions persist in SQLite, and the one stream updates the metrics and stops on disconnect. |
| [Orrery](../examples/standalone/orrery/test_browser_smoke.py) | Two local MCP calls appeared newest first. | The same calls appear as two direct activity rows. The waiting prompt disappears, and closing the page removes the one subscriber. |
| [LLM Minimal](../examples/standalone/llm_minimal/test_browser_smoke.py) | The response that started a stream cleared a newer prompt draft. | A draft typed while the start request is in flight survives. A shorter answer replaces the previous answer, each stream closes, and the full-page form still submits a native POST. |
| [Tools](../examples/standalone/tools/test_browser_smoke.py) | The feed recorded calls newest first while the waiting prompt remained visible. | Local MCP calls update the activity log and in-memory notes. The waiting prompt disappears and a separate draft stays intact. |
| [Tool HITL](../examples/standalone/tools_hitl/test_browser_smoke.py) | The SSE extension URL failed to load. With the legacy extension supplied locally, denying a request kept the note but the reply claimed it was cleared. | Ask starts the stream. Deny keeps the note, Approve clears it, and both replies match the stored result. A decision without a valid CSRF token returns 403. |
| [Pokédex](../examples/standalone/pokedex/test_browser_smoke.py) | Returning from a detail page cleared the search and view filters. Scrolling appended page two. | The detail URL preserves the search, type and list view on return. Scrolling still fetches page two once and displays 24 unique entries. |
| [Returns Gallery](../examples/standalone/returns_gallery/test_browser_smoke.py) | One fragment click showed two result values. The validation form relied on script attributes and defaulted to GET. | Fragment, Page, OOB, and mutation targets update in place. A 422 retains the submitted values, native validation preserves the current counter, a native increment follows a 303, and the five-item SSE demo closes. |
| [Hacker News](../examples/standalone/hackernews/test_browser_smoke.py) | List, detail, and return to the list opened three SSE requests. | The same navigation keeps one connection. List updates avoid the detail DOM, and the list shows the current score when it returns. |

The model and approval streams use local fixtures. Hacker News uses local story
data, Pokédex uses seeded SQLite without loading sprites, and Orrery invokes
sample tools without calling a hosted deployment. The Returns Gallery baseline
did not exercise scripted validation because its response-targets asset was
unavailable offline. The migrated Gallery smoke checks the completed Stream and
Suspense content. The separate Suspense Dashboard check above measures when
content appears.

## ChirpUI shell pilot

Islands Shell previously loaded a new document after every boosted sidebar
request. Declaring the shared shell domain and outlet lets Chirp serve the next
page in the same frame. The example uses managed htmx 4.0.2 and the Alpine
scripts supplied by `use_chirp_ui()`.

Chromium follows Overview → Watchlist → About → Overview. All three clicks
update the URL, active sidebar link, breadcrumb and document title. The browser
loads one document, cancels the old ticker timers and increments the remounted
counter once per click. A direct visit with JavaScript disabled renders the
shell and page content. Shell OOB and Pages Shell exercise the existing htmx 2
layout and SSE controls. [Islands Shell browser test](../examples/chirpui/islands_shell/test_browser_smoke.py)

In Contacts Shell on htmx 2.0.10, deleting a contact replaced the directory
and discarded a different contact’s open editor. With managed 4.0.2, deleting
Bob from the Engineering view updates the counts while Alice’s original input
keeps its draft and text selection. Previously, clicking Save with JavaScript
disabled sent no request. A native Save now displays validation errors or
persists the edit and redirects to the filtered directory.
[Contacts Shell browser test](../examples/chirpui/contacts_shell/test_browser_smoke.py)

On htmx 2.0.10, opening a board and then its thread loaded two more documents. Forum Shell on managed 4.0.2 keeps its original shell for both clicks. One reply mentioning two characters creates one post and raises the shell unread count from seven to eight. Both mentions persist on a fresh visit. Posting also works with JavaScript disabled. [Chromium test](../examples/chirpui/forum_shell/test_browser_smoke.py)

On htmx 2.0.10, dragging a step changed the recipe order but discarded text being typed in the Add form. On managed 4.0.2, the same drop sends one CSRF-protected POST and keeps the original input and its draft. The step list and preview agree after reload, and adding or removing a step updates the count. [Chromium test](../examples/chirpui/sortable_reorder/test_browser_smoke.py)

LLM Playground on htmx 2.0.10 initialized two Alpine versions and left both cards showing “Generating…” after their streams completed. With managed 4.0.2 each card displays its own model’s output, even when the responses overlap, and closes its connection on completion. The theme toggle runs with one Alpine instance. Submitting a blank prompt starts no streams. [Chromium test](../examples/chirpui/llm_playground/test_browser_smoke.py)

## Pounce dependency

Chirp requires `bengal-pounce>=0.9.3` from PyPI. Version 0.9.3 fixes the HTTP/1.1 stall when a browser reuses a stylesheet connection for a finite SSE stream. The generated SSE browser test checks the greeting and terminal event on one subscription with both htmx 4.0.2 and the 2.0.10 rollback. [Pounce 0.9.3](https://pypi.org/project/bengal-pounce/0.9.3/) · [Keep-alive fix](https://github.com/lbliii/pounce/pull/328)

Generated hypermedia projects track upstream Chirp in `tool.uv.sources`. In a new project, lock the dependencies and confirm the installed server version.

```sh
uv lock
uv sync --locked
uv run --locked python -c "from importlib.metadata import version; print(version('bengal-pounce'))"
```

## Review the migration inventory

The pinned 4.0.2 upgrade checker reports 129 matches across 33 of 233 scanned files. It consumes static HTML and JavaScript. Rendered-page tests also exercise Python-generated layouts, tool logs and conditional branches. Reproduce the inventory from the repository root:

```sh
python scripts/htmx4_upgrade_check.py . --check docs/audits/htmx4-default-inventory.json
```

| Matches | Scope and disposition |
| ---: | --- |
| 58 | ChirpUI examples using their existing shell and client integration. The layout-owned pins and their legacy wiring remain compatibility examples. |
| 2 | Forum Shell uses the compatibility event for the chirp-ui CSRF listener. Its reply form explicitly selects the thread target inside the boosted shell. |
| 1 | Sortable Reorder adapts the chirp-ui CSRF compatibility event for managed 4.0.2. Chromium checks the CSRF header and form token on a real drop. |
| 1 | Contacts Shell adapts the htmx 2 compatibility event for the CSRF listener in the chirp-ui 0.11.4 shell. |
| 2 | Contacts Shell scopes directory requests inside the boosted shell. Its filters and inline editing controls select the directory fragment explicitly. |
| 2 | Contacts and Contacts Shell use native 4.0.2 `hx-disable` to disable their Add controls during submission. |
| 7 | Kanban uses native 4.0.2 `hx-disable` to disable Add and move controls during requests. |
| 2 | Kanban’s edit form and its Cancel button each declare their own target and swap. Saving and canceling both replace the selected card. |
| 1 | Chat Room uses the native 4.0.2 `hx-disable` attribute to disable controls during a request. |
| 4 | Todo uses native `hx-disable` on Add. Each of its three mutation controls sets its own `hx-headers` and request URL. Chromium verifies the CSRF token on all three requests. |
| 5 | The explicit 2.0.10 managed rollback example uses the legacy SSE extension. Its browser test verifies the matching client, stream, and terminal event. |
| 3 | The DevTools inheritance fixture intentionally demonstrates implicit inheritance. The Ollama composer has two inheritance matches on its nested form controls. The bundled compatibility extension supplies inheritance, and Chromium exercises submission during streaming. |
| 22 | DevTools collectors and error diagnostics recognize both generations of lifecycle events and identify removed response headers. These occurrences enable inspection of legacy apps. |
| 14 | Shared SSE and invocation-log templates, skill console, shell actions, and focus handoff support both dialects. The checker reads both branches together and flags the native v4 `hx-disable` selector too. Runtime tests exercise actual default and rollback output. |
| 5 | Boundary fixtures intentionally describe legacy SSE markup. |

The [per-file inventory](audits/htmx4-default-inventory.json) records each location and checker message. Shipped default-path fixes include the shell action’s request-time disabled state, focus handoff after a swap, and newest-first tool log streaming. Use the browser tests to detect regressions in behavior that the static checker cannot distinguish.

## Compatibility window and release evidence

Chirp supports the explicit 2.0.10 rollback through the first minor release series that ships the new default, including patch releases. Chirp's runtime and scaffold maintainers own the legacy markup, wire framing, and browser checks during that window. Retiring the pin requires a subsequent release decision, a migration notice, and a passing migration of every first-party consumer that still depends on the legacy dialect.

A marked core suppresses the whole injected bundle. An existing app that sets `htmx=True` and serves its own htmx 2 core must specify `htmx_version="2.0.10"` before taking this upgrade, even if the URL of its core does not include a version. To migrate, remove the manual core and old SSE extension or supply the matched 4.0.2 bundle. Convert `sse-connect` and `sse-swap` together with their server event framing, run `app.check()`, and exercise a real swap. For rollback, restore the old pin and the corresponding templates together.

The pinned downstream release canary exercises eleven cases against an installed Chirp wheel. Its unmodified constructor requests managed htmx and its layout supplies a legacy core. Four cases encounter startup contract errors with the new default. All eleven pass when the consumer explicitly selects 2.0.10. Keep the raw result visible until the consumer adopts the pin or migrates. [Canary workflow and ownership](release-policy.md#furatena-compatibility-canary)

htmx published alpha and beta packages followed by 4.0.0, 4.0.1, and 4.0.2. Its package history and Git tags contain no 4.0.0 release candidate. Chirp uses browser evidence for its supported beta and the released 4.0.2 bundle. The original release-candidate soak criterion is inapplicable to this release sequence. [Published package history](https://registry.npmjs.org/htmx.org) · [Upstream release checklist](https://github.com/lbliii/chirp/issues/551)
