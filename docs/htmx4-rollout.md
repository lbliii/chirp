# Shipping htmx 4 in Chirp

An application selects upstream 4.0.2 with `AppConfig(htmx=True, htmx_version="4.0.2")`. This is the first milestone toward changing the framework default. Issue [#551](https://github.com/lbliii/chirp/issues/551) owns that release decision.

## Provision one browser runtime

At freeze time the exact pin selects core, the htmx 2 compatibility extension, and the native SSE extension from one package release. On 4.0.2 the end-of-body core script executes during parsing. Both extensions run before DOMContentLoaded, when core first processes the page. The existing `4-preview` marker identifies the integration on both 4.0.2 and beta5. The version marker distinguishes the two. Keep the beta5 opt-in for applications that still use its SSE lifecycle names. Keep 2.0.10 as the baseline for new applications during this milestone.

A self-hosted layout has one authority for the version, its marked core script. Check its policy and both companion scripts against that core. Select the version in AppConfig as well when using typed v4 SSE. In a managed application, a manual core marker suppresses all injected scripts, so a manual bundle must also agree with the configured version. For both paths, exercise a complete stable bundle and then change just one extension or the policy to beta5. A mismatch must surface in diagnostics.

## Prove what the browser sees

| Journey | Observable result | Control |
| --- | --- | --- |
| Load a managed page and click a fragment action | The browser loads exactly one matching bundle. The action replaces its target and the surrounding shell keeps its identity. | Unsupported v4 pins fail during freeze. An application selecting 2.0.10 gets its existing core. |
| Receive a live update | A rendered block reaches its target. The app can observe the SSE connection opening and closing through Chirp's lifecycle bridge. | A beta5 application still uses beta5 lifecycle events. A named SSE message remains an event. |
| Submit the Ollama example's streaming form | The POST streams the submitted message and assistant output into the transcript. No second GET starts that completion. | A second draft typed while tokens arrive retains its value, focus, and selection. Non-streaming mode still completes and a blank submission starts no model work. |
| Opt a generated SSE app into 4.0.2 | Its layout, SSE attributes, and emitted stream agree with the configured pin. | Generate the same project with its original defaults and verify its existing browser dialect. |

Use HTTP assertions for negotiation and browser assertions for mutations, focus, and request count. Offline browser tests should load hash-verified bytes for the selected release. Mock the model service to make chat tests deterministic.

## Promote the default

1. Evaluate the remaining generators and first-party examples as generated source, rendered pages, and browser journeys. Classify each as migrated or as a deliberate compatibility fixture. Cover forms and CSRF, shell navigation and focus, out-of-band regions, streaming, islands, and JavaScript-disabled submission. The scaffold and example migration scopes are tracked in [#688](https://github.com/lbliii/chirp/issues/688) and [#689](https://github.com/lbliii/chirp/issues/689).
2. Run the unit, contract and browser suites on the selected release and the declared rollback configuration. Review the stable upstream checker inventory, including its blind spots in Python-generated HTML. Exercise the supported QUERY client or document its independent release boundary.
3. Collect the release gate's candidate/final soak and pinned downstream canary evidence. Update the default, generated examples, support window and migration instructions together after maintainer review. [Release gate](https://github.com/lbliii/chirp/issues/551) · [Migration documentation scope](https://github.com/lbliii/chirp/issues/690)

An application can roll back its managed pin to 2.0.10 after restoring the corresponding template attributes and SSE event dialect. Re-run the same browser journey on that configuration.
