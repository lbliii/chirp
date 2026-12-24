# Desktop wiring for Plume apps (desktop blocker 7 of 7)

Status: draft for Lawrence's review. Branch `chirp/desktop-plume-app-wiring` in lbliii/chirp.
Code: `desktop/chirp_desktop/plume_app.py`, `desktop/chirp_desktop/native.py`, small changes to
`bridge.py`, `host.py`, `build.py`. No change to the Chirp wheel.

## 1. Problem

Perch can open any Chirp app in a window, and Plume's `route_app` already returns one. What
was missing to make a Plume route tree a working app rather than static screens:

* one entry point that builds the app *and* registers its Python side: post handlers
  (forms), data loaders, and live streams;
* a way for pages to ask for native things: pick a folder, export or save a file, and
  flush unsaved state (the composer draft) when the window closes;
* a desktop page script for those native calls.

Real Sunwell does folder pick, chat export, image save and the draft flush through its own
Cocoa handlers and a custom entry point. This spec replaces that with generic, named
operations.

## 2. What other work owns (not rebuilt here)

| Piece | Owner | What this branch does with it |
|---|---|---|
| Post handlers: `Actions`, `route_app(actions=)`, `plume.js` runtime | plume/form-submissions | forwards `actions`; checks every post has a handler |
| Live data: `LiveHub`, `route_app(live=, live_authorize=)`, `?plume-live=1` SSE, `/_plume/live.js` | plume/live-data-subscriptions (section 9) | forwards `live`; closes the hub on shutdown; thread-safe `publish()` |
| Loaders: `Loaders`, `route_app(loaders=, services=)` | plume/python-data-loaders | forwards both; loads the tree with them for the checks |
| Partial refresh: `render_region`, the `Vary` header | plume/partial-refresh-regions | nothing; ordinary GETs through the window |
| State across navigation (sessionStorage, `ChirpState`) | plume/state-across-navigation | nothing; the window keeps sessionStorage for its life |
| Shared data folder | plume/shared-data-folder | nothing; read at startup inside Plume |
| Islands: `chirp.ext.alpine_islands` | Chirp `plume/alpine-islands` | reused as is: Plume mounts it, the window serves its GET script |
| PyInstaller bundle and template loading from a frozen bundle | plume/frozen-bundle-packaging | lists the two new modules as hidden imports; perch.js is a Python string, so no data file |

Everything Plume adds is an ordinary route on the Chirp app, so the window's launch cookie
already guards it. No new transport: websockets stay closed in the window (1008), and live
data uses SSE on the page URL.

## 3. Interface

```python
from chirp_desktop.bridge import Field
from chirp_desktop.native import Export
from chirp_desktop.plume_app import PlumeDesktop

desk = PlumeDesktop(
    "app",                      # the route tree folder
    actions=actions,            # plume.actions.Actions
    loaders=loaders,            # plume.loaders.Loaders
    services=store,             # handed to loaders as ctx.services
    live=LiveHub(),             # plume.live.LiveHub
    own_posts=["/upload"],      # posts answered by your own Chirp routes
    # any other keyword goes to route_app / AppConfig
)

@desk.native.folder("project.open")
def opened(path, values):          # runs after the user picks a folder
    return {"name": path.name}     # only this reaches the page

@desk.native.export("chat.export", fields={"chat": Field(str, max_length=64)})
def export(values):                # bytes first, then the save dialog
    return Export(render_markdown(values["chat"]), "chat.md")

@desk.native.flush("composer.draft", fields={"text": Field(str, max_length=8000, required=False)})
def draft(values):
    drafts.save(values.get("text", ""))

desk.publish("runs/r1/status", {"id": "r1", "status": "running"})  # any thread
app = desk.app                     # [tool.perch] app = "myapp.desktop:app"
desk.run(title="Sunwell")          # or: perch run
```

In a page:

```html
<form data-perch-flush="composer.draft"><textarea name="text"></textarea></form>
<button data-perch-call="project.open"></button>        <!-- result as a perch:result event -->
<button data-perch-call="chat.export" data-perch-field-chat="c1"></button>
```

Scripts can call `Perch.call(name, values)` (a promise) and `Perch.flushAll()`.

## 4. Startup behavior

All checks run in the constructor, before any port or window opens. Each failure is a
`DesktopWiringError` with a message that names the fix.

1. Plume must be installed. Each feature keyword given must be a named parameter of the
   installed `route_app`. `**config` does not count, because it would pass the keyword to
   AppConfig and fail later or silently. The error names which Plume work adds the keyword.
2. The tree is loaded once with the loader registry. Every post interaction must have an
   `Actions` handler or be listed in `own_posts`. On the web, Plume allows a missing handler (it
   warns). In a desktop app a missing handler is a button that does nothing, so it is an error.
3. A tree with `@live` entries needs a hub. A hub with no `@live` entries is a logged warning.
4. `route_app` builds the app. The bridge and the native access are attached to it by
   identity, the same way `bridge.attach` works, so `perch run` with `app = "...:app"` picks them up.
5. `/_perch/perch.js` is added as a route, and a middleware adds its `<script defer>` tag to
   every full HTML document (bodies with `</head>`). Fragments, JSON and streams pass through.
   When the page has a CSP nonce on a script, the tag reuses it.
6. `on_startup` records the server loop for `publish()`. `on_shutdown` clears it and calls
   `hub.close_all()`.

## 5. Runtime behavior

* **Posts.** The page's `plume.js` posts with `X-Plume`. WindowSession checks the cookie, Host and
  Origin, then Plume runs the handler and returns the block.
* **Live.** The page's `live.js` opens `GET <page>?plume-live=1`. `desk.publish` from any thread goes
  through `loop.call_soon_threadsafe(hub.publish, ...)`. On the loop thread it publishes directly.
  Before startup or after shutdown it returns False and does nothing. Topic or payload errors
  from a cross-thread publish are logged, because the caller has already moved on.
* **Native calls.** `POST /_perch/bridge/<name>` with a JSON or form body. `folder` opens the native
  picker, then calls the handler with the path. `export` calls the handler for the bytes (64 MB
  cap), opens the save dialog with the suggested name stripped to a bare file name, and writes
  to a temporary file in the target folder before renaming it. The reply carries only the
  file name. Dialogs run in a worker thread, and pywebview moves them to the GUI thread.
* **Flush.** perch.js posts each `data-perch-flush` form 400 ms after typing stops, when the window
  hides, on `pagehide`, and before a boosted link navigation.
* **Close.** When the app has flush operations, the first close (close button or Cmd-Q) is
  held. A worker asks the page for `Perch.flushAll()`, waits at most 2 seconds, then destroys the
  window. That second close passes through. The app's own close hooks still run first and can
  veto. SIGTERM and SIGINT skip the hold, so at most the last 400 ms of typing can be lost then.

## 6. Security model

* **One gate.** Every request, including Plume posts, live streams, scripts and native calls,
  passes WindowSession first. That means the one-time launch URL, then an HttpOnly,
  SameSite=Strict window cookie, the exact loopback Host, and for writes the exact Origin.
  A web deployment never wraps the app in WindowSession, so `/_perch/bridge/*` does not exist
  there.
* **Allow list.** Nothing is allowed by default. Only names the app registered exist; any other
  name is 404. Fields are typed and declared, and unknown, missing or ill-typed fields are 400.
  Body limit 16 KB, POST only.
* **The page never chooses a path or file contents to write.** Export bytes come from Python,
  and the location comes from the user in a native dialog. The dialog is the consent. Folder
  picks hand the path to Python only, and the page sees what the handler returns.
* **One dialog at a time.** A second dialog request while one is open is 409, so a page cannot
  stack dialogs.
* **No headless dialogs.** In `--service` mode there is no window, so dialogs answer 503.
* **Errors.** A handler can raise `BridgeError(status, message)` for a chosen 4xx or 5xx with a
  safe message. Any other exception is a generic 500, and the traceback stays in the log.
* **CSRF.** The window gate already enforces cookie plus Origin on writes, so Plume's token CSRF
  stays off by default. Plume's own same-origin check still runs.

## 7. Failure modes

| Case | What happens |
|---|---|
| Post with no handler | startup error listing the paths (or declare them in `own_posts`) |
| Installed Plume lacks a feature | startup error naming the missing keyword and the Plume work that adds it |
| `@live` tree without a hub | startup error |
| Handler raises | Plume answers 500 with a short message; the page shows its error state |
| Stream drops (lifetime, network, drain) | `live.js` reconnects with `Last-Event-ID` and replays from the ring; on window close the drain ends streams, then the hub closes |
| Hub full | 503 with `Retry-After` from Plume; the page backs off |
| Publish before start or after stop | returns False, nothing sent |
| Native call not registered | 404 |
| Native call from outside the window (no cookie, wrong Origin) | 403 before the bridge |
| Native call while a dialog is open | 409 |
| No window (headless) | 503 |
| User cancels the dialog | 200 with `{"cancelled": true}`, nothing written |
| Handler denies on purpose | `BridgeError` status and message |
| Page never answers the close flush | window closes after 2 s anyway, and a warning is logged |
| perch.js fails to load | pages still work; native buttons do nothing, and drafts rely on the app's own posts |

## 8. Tests

`desktop/tests/test_plume_app.py` (integration, real Pounce loopback via `serve_window`, no window):

* A sample tree with one post handler, one `@live` entry, a draft form and native operations:
  the page gets the perch.js tag, the live manifest and plume.js. The post runs the Python
  handler and returns only the block. Posts with a foreign Origin or no cookie are 403 and the
  handler never runs. An SSE stream on the page URL gets a `publish()` from another thread.
  Folder pick, export to disk and draft flush all work. An unknown operation is 404, and a
  native call without Origin is 403. After close the hub has no connections and `publish()`
  returns False.
* One Python loader read in the window (runs when the installed Plume has loaders).
* Startup errors: missing handler, `own_posts` escape, live tree without a hub, publish before
  serving.

`desktop/tests/test_native.py` (unit, ASGI through WindowSession): headless 503; cancel writes
nothing; export writes only where the user picked, with a bare suggested name, and refuses a
path field; a second dialog is 409; `BridgeError` status; the close holds, flushes and
destroys; a hung page still closes; no hold without flush operations; script injection only in
full pages, keeping the nonce; a missing Plume feature is named; features are forwarded.

The integration tests skip when Plume is not installed, which is the case in Chirp's CI today.
They ran locally against form submissions plus live data merged together, and the loader
test ran against the loaders branch.

## 9. Not in this branch

* Windows, menus and notifications are still missing. `native.folder/export/flush` is the
  pattern to extend.
* An image save is an `export` with bytes; there is no clipboard or drag-out.
* Wiring Sunwell itself (its composer, export and folder pick) onto these operations.
* Kida 0.15.0 release prep breaks Chirp's page-shell contract test (`page_root` and
  `page_root_inner` reported missing, because inherited blocks now need `follow_extends=True`).
  It does not affect this branch and is not fixed here.

## 10. Decisions for Lawrence

1. The entry point lives in the Perch package (`chirp_desktop.plume_app`), not in Plume or the Chirp wheel, and imports Plume only when it is used.
2. A post with no handler is a startup error on desktop, though Plume only warns on the web. Hand-written routes are listed in `own_posts`.
3. Handlers are passed in explicitly. The desktop entry point does not auto-load `actions.py` or `loaders.py` the way `plume serve` does.
4. Native calls are opt-in and named. Folder, export and flush are the three kinds for now.
5. The page never sends a file path or file contents to write. The native dialog is the consent.
6. One dialog at a time (409 otherwise), and no dialogs in headless mode (503).
7. Closing with unsaved drafts holds the window for at most 2 seconds to flush. Forced quits skip the hold, and drafts also save 400 ms after typing stops.
8. Token CSRF stays off in the window, because the window cookie plus the Origin check already guard every write.
9. Live data stays on SSE. Websockets stay closed in the window.
10. perch.js is added to every full page by middleware, not by Plume templates.
