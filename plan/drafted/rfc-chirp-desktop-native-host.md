# Chirp Desktop native host

**Status**

Proposed design. An experimental Swift library is available for applications that opt into it from a pinned local checkout. The desktop CLI still uses PyWebView for the window and PyInstaller for packaging. The service adapters, bundle assembler, and release workflow described below are proposed.

## Decision

Keep Chirp Desktop in the Chirp repository as a companion to the web framework. Add a first-party Swift Package for the macOS window host and keep the Python distribution name `bengal-chirp-desktop` for the CLI, verified web assets, and build adapters. Keep core `bengal-chirp` independently installable for web deployment. Apps link the Swift host into their own executable and distribute their own signed bundles.

Use one downstream app with a long-lived service to prove the integration. Use an in-repository sample with a window-owned service to prove that a new app can start from the shared tooling. These are two lifecycles for an existing Chirp HTTP application. The initial release targets macOS on Apple silicon. Select and document the deployment target from the SDK APIs actually used and the downstream support floor before the first preview. Follow-up targets need their own compatibility decisions and testing.

## Ownership and packaging

| Component | Owns |
| --- | --- |
| Core Chirp | ASGI routes, templates, forms, streaming, and server-side behavior shared by desktop and browser runs |
| Chirp Desktop Swift Package | AppKit lifecycle, window settings, WebKit configuration, navigation and message dispatch, close coordination, and a testable host API |
| Chirp Desktop Python package | `chirp-desktop` CLI, verified htmx assets, existing launch-session helpers, and a build plan for gathering the Python payload and assembling app bundles |
| Application | Product executable, lifecycle selection, trusted service endpoint, privileges it exposes to the page, product UI, bundle identity, signing and release |

Start with a Swift Package inside `prototypes/chirp_desktop` alongside the Python project. A downstream macOS build can depend on a pinned package revision from a Chirp checkout while the interface settles. Keep Python and Swift tooling in one repository so integration fixtures can exercise both sides of a change. The stable in-repo location can be decided before publishing the first supported release.

Expose PyWebView through an explicit legacy extra before changing its default. Maintain the current host while apps cut over. Keep frozen Python packaging as its own build concern so the native window can use a development interpreter or a bundled helper. Publish the Python package to PyPI when the versioned consumer contract and compatibility checks are ready. It should install on its supported development platforms without fetching AppKit, a Mac executable, PyWebView, or PyObjC by default. For normal remote SwiftPM consumption, expose a repository-root manifest that points its target paths at the host sources and tag it in the Chirp repository. SwiftPM resolves remote packages from a root manifest. Until that entry point is ready, use a pinned checkout and a local package path. Test and record the compatible pairing of Swift source and the Python package. Keep packaged app downloads separate.

## Host contract

Keep the first Swift API small. The types below describe the proposed surface and can change during the first integration.

| Input or hook | Behavior |
| --- | --- |
| Window configuration | Title, initial and minimum size, activation behavior, and test-only window visibility. AppKit work stays on the main actor. |
| Launch URL | Accept an HTTP(S) IPv4 or IPv6 loopback URL, or an explicit local host form validated by the adapter. Reject user info and malformed ports. Bind the window to the exact scheme, host, and port accepted at launch. The app owns how a launch URL is obtained. |
| Navigation | Use a nonpersistent WebKit data store. Admit first-party navigation for the bound origin and apply explicit app policy to external links, new windows, and frames. Open a permitted external top-level link through the system browser where the app supports it. Keep local file URLs and unexpected schemes out of the workbench. Cross-origin embedded content can remain available under the app's frame policy without acquiring native capabilities. |
| Named native handlers | Each application registers the named operations it supports and validates typed payloads. The common dispatcher checks the originating WebKit view, main frame, current top-level document, and exact security origin before invocation. Expose only those named operations through the desktop bridge. Scope replies to the request and discard stale work after navigation or close. |
| Downloads, file UI, media | Route explicitly permitted downloads to app delegates. Apps choose allowed sources, destinations, and cancellation behavior. Keep microphone permission under OS and WebKit control and enforce the app's frame and origin policy. |
| Close and quit | Run the optional app hook asynchronously, with a deadline and exactly-once completion. Handle both the window close button and app termination, cancel pending work on teardown, and keep the main loop responsive. The lifecycle adapter decides what closing a window means for the service. |
| Failure events | Report startup timeout, invalid handshake, navigation failure, and renderer termination with a native retry or close action. Observe process exit directly for a helper the host owns. For the durable service, show an error when navigation or reconnect fails. Retry obtains a fresh launch URL. Logs can include error codes and stage names. |

Use real WebKit behavior for native integration proof. Keep test-only controls for navigation completion, JavaScript evaluation, window sizing, and visibility in the fixture or test target. Reuse those capabilities through a narrow test harness as downstream checks migrate. [WebKit navigation and delegates](https://developer.apple.com/documentation/webkit/webkit-for-appkit-and-uikit) · [Nonpersistent WebKit data stores](https://developer.apple.com/documentation/webkit/wkwebsitedatastore) · [Deferred app termination](https://developer.apple.com/documentation/appkit/nsapplication/terminatereply/terminatelater)

## Service startup and the app bundle

Use two executables in the app bundle. A Swift executable starts the UI and an app-owned Python helper dispatches service and tool commands. Package the Python helper as a PyInstaller onedir payload in a nested bundle location that preserves its runtime-relative library layout. Resolve paths from the enclosing app bundle so Finder, drag-install, and renamed or relocated copies use the same path. Confirm the layout in the first signed preview.

The product adapter starts its helper with a dedicated launch command. The helper writes exactly one newline-terminated JSON object to a private stdout pipe and closes that channel, with a maximum of 4 KiB including the newline. The first version uses `{"protocol":1,"launch_url":"http://127.0.0.1:PORT/..."}`. The host reads asynchronously and requires EOF within a 30-second startup deadline. Reject truncated, oversized, trailing, malformed or unsupported-version responses and close the failed exchange. Reserve stderr for diagnostics and keep the ticket out of process arguments, shell commands, telemetry, user errors, and logs. A retry starts a new exchange. A durable launch command exits after returning the response. Observe the command's exit status separately from the service's HTTP connection.

- **Durable service.** Reuse the application's existing singleton and authentication. Python starts or reconnects to the service and mints a fresh one-time launch URL per window. Closing or quitting the GUI leaves in-flight work and the service alive. Keep background session state and storage under the app's existing ownership.
- **Window-owned service.** A reference adapter holds the helper open while the host window is alive. The helper starts the existing private Chirp loopback server, returns its ready URL, and shuts that service down when it receives `stop\n` or EOF over stdin, a separate control channel. The parent allows 5 seconds for graceful exit, then terminates the owned helper and reports a shutdown error. The durable adapter closes its control channel after startup and does not stop the durable service when the UI quits. The two adapters use the same window API.
- **Trust boundary.** Keep loopback bind, one-time ticket redemption, Host and Origin validation, and session cookies in the Python service. The host enforces its own origin and frame rules before invoking native operations. A new window waits for a newly minted ticket. Python and Swift commands use argument vectors and explicit bundle-relative paths.

Bundle assembly stages the Swift executable, Python runtime and resources, app metadata, and icons. Sign nested executable code before signing the enclosing bundle. The product owns its ID, certificate and permission descriptions. Verify upgrade behavior for saved credentials and OS permissions because the Python helper and Swift executable have distinct identities. Sign and verify the complete artifact before making it the default build path.

## Free-threaded Python

Keep the first consumer on CPython 3.14t. Verify both the build configuration and the live GIL state in the packaged service after representative workloads, including imports triggered by tools, replay and MCP. A probe in the Swift process or short-lived Python launcher cannot establish the service's runtime state. Run existing flow checks with the packaged interpreter, preserve single-owner writes and explicit synchronization, and keep any performance refactor out of the host cutover.

After parity, profile a CPU-bound candidate such as local indexing or document rendering. Try a bounded worker pool over independent inputs. Compare service CPU and memory, total work throughput, and p95 foreground first-text and replay latency against the same native-host baseline. Keep the simple implementation if user-visible latency or throughput fails to improve. [Python's free-threading guide](https://docs.python.org/3.14/howto/free-threading-python.html)

## Implementation sequence

These are proposed work items and dependencies for planning. Create and track work in GitHub when authorized.

| Work item | Depends on | Deliverable and acceptance evidence |
| --- | --- | --- |
| 1. Capture prototype behavior | — | Record existing launch, window settings, native capabilities, browser links, close and quit, media policy, helper commands, packaging and GIL checks. Record a comparable packaged size and startup or replay baseline. |
| 2. Separate optional Python backends | 1 | Make native host assets and build planning usable without GUI imports. Introduce explicit legacy opt-in, update existing callers, and prove core, native-tooling, and legacy installations resolve their expected dependencies and entry points. |
| 3. Build Swift host and fixture | 1 | Launch a real loopback page in a signed or development-signed Swift window. Verify allowed navigation, external-link handling, isolated data store, request and reply framing, positive and denied native messages, and close and quit. Coordinate the public API before either consumer copies it. |
| 4. Ship first downstream preview | 2, 3 | Build a signed Swift shell and frozen CPython 3.14t helper. Open the real workbench through its existing one-time URL. Verify first launch, reuse, restart, relocation, safe startup errors, and command dispatch. Keep this preview opt-in during parity work. |
| 5. Port downstream native capabilities | 4 | Port app-owned dialogs, downloads, draft preservation, browser sign-in, and optional capabilities. Verify same UI behavior, media permissions, and that blocked frame/origin requests have no native effect. Migrate native checks off PyWebView internals. |
| 6. Cut over and remove legacy dependencies from downstream | 5 | Make the new preview the default after verified Mac runs. Remove PyWebView and PyObjC from the downstream runtime lock and app bundle. Check the live packaged service remains GIL-free after representative work. Document the previous signed preview as the rollback artifact. |
| 7. Prove another consumer and prepare a release | 2, 3, 6 | Package the in-repo window-owned sample from a clean consumer environment. Verify automatic shutdown and document integration. Give the Python distribution and Swift source a documented version relationship. Publish only after approval and after a fresh-directory install has verified the intended package sources. |

Work items 2 and 3 can run in parallel with explicit ownership of the Python and Swift surfaces. Treat the first signed downstream preview as the first integration milestone. Promotion is a separate decision after parity, clean-install proof, and the dependency-removal check. Keep existing format compatibility so reverting the app binary can reopen the same service data.

## Verification and release gates

| Gate | Evidence |
| --- | --- |
| Unit and HTTP boundary | URL and origin normalization, navigation/bridge decisions, allowed and denied frame inputs, launch command failures, versioned handoff parsing, one-time tickets, and close deadline behavior |
| Live Mac host | Main-frame handlers succeed, cross-origin frames and stale documents have no native effects, confirmed fixture download and cancellation, external links follow policy, normal close and Cmd-Q finish the draft hook |
| Signed downstream app | Clean launch and relocation, existing state and credential access, microphone prompt and capture in a dedicated Mac test session, tool and terminal modes, task survives app quit and resumes on reopen, no old GUI packages in dependency closure or bundled archives |
| Release and operations | Clean installation from the documented package source, checked bundle and signing records, downloadable preview, compatible data after rollback, no private data or ticket in diagnostics |
| Performance | Compare packaged size and first window/replay measurements with baseline, preserving the existing foreground latency measurements under load. Treat gains as results to measure and track regressions separately from dependency removal. |

## Design choices to confirm during the first preview

- Check the minimum macOS version and the nested helper's bundle layout against the first target's deployment needs.
- Confirm which navigation, media, and test capabilities belong in the shared API by exercising the fixture and the durable downstream consumer.
- Agree the package layout and first supported release pairing for Python tooling and Swift source. A separate repository is an optional later organizational change.
- Preserve the current Mac scope. Add Windows or Linux hosting, updaters, and broader distribution workflows when a consumer requires them.
