---
title: Managed htmx and rollback
description: Run htmx 4.0.2 with Chirp, validate self-hosted assets, and roll back to the htmx 2 baseline
draft: false
weight: 39
lang: en
type: doc
tags: [htmx, preview, csp, app-check]
keywords: [htmx 4, htmx-2-compat, hx-sse, rollback, self-hosting]
category: guide
---

## Enable managed htmx

Enable managed loading to use the fork’s default htmx 4.0.2 bundle.

```python
from chirp import App, AppConfig

app = App(AppConfig(htmx=True))
```

Chirp injects these classic scripts once, in order, at the end of the body.

1. `dist/htmx.min.js`
2. `dist/ext/htmx-2-compat.min.js`
3. `dist/ext/hx-sse.min.js`

All three URLs use the selected package version. Each script carries the same
request CSP nonce and exact tier/version metadata. The `4-preview` marker
identifies Chirp’s v4 integration for both 4.0.2 and the earlier
`4.0.0-beta5` pin. Existing apps can keep selecting beta5 explicitly. A core marker already in
the document suppresses the entire managed bundle, not just the first script.

## Self-host the complete bundle

To serve the assets locally and use Chirp’s v4 SSE framing, select
`AppConfig(htmx=True, htmx_version="4.0.2")` and supply the complete marked
bundle in your layout. The core marker suppresses managed injection. Copy the
three matching files from the upstream package and render the policy first. Load
the 4.0.2 core as a parser-blocking script near the end of the body. Defer both
extensions. This lets core wait for DOMContentLoaded, so a slow SSE script
can register before the browser processes connection elements.

```html
<meta name="htmx-config"
  content='{"noSwap":[204,304,"5xx"],"defaultTimeout":60000,"compat":{"swapErrorResponseCodes":true}}'
  data-chirp="htmx-config" data-chirp-htmx-tier="4-preview"
  data-chirp-htmx-version="4.0.2">
<script src="/static/htmx.min.js"
  data-chirp="htmx" data-chirp-htmx-role="core"
  data-chirp-htmx-tier="4-preview"
  data-chirp-htmx-version="4.0.2"></script>
<script defer src="/static/htmx-2-compat.min.js"
  data-chirp="htmx-extension" data-chirp-htmx-extension="compat"
  data-chirp-htmx-tier="4-preview"
  data-chirp-htmx-version="4.0.2"></script>
<script defer src="/static/hx-sse.min.js"
  data-chirp="htmx-extension" data-chirp-htmx-extension="sse"
  data-chirp-htmx-tier="4-preview"
  data-chirp-htmx-version="4.0.2"></script>
```

For a browser-only integration, `htmx=False` lets your template own all the
scripts. Static checks can validate the declared bundle in that mode.
Chirp’s server uses its legacy SSE dialect when managed htmx is disabled.
Use the configured-pin approach above for typed v4 SSE fragments and signals.

Local artifact integrity remains your deployment responsibility. Chirp does
not add a configurable CDN base or infer extension versions.

## Browser-default contract

The managed bundle applies the following browser policy.

| Surface | Managed htmx 4 contract |
| --- | --- |
| Inheritance | `htmx-2-compat` temporarily restores implicit inheritance; `app.check()` warns so templates can move to `:inherited`. |
| Error swaps | 4xx HTML swaps, including `ValidationError` 422 fragments. 5xx does not swap unless a local `hx-status:5xx` target opts in. |
| OOB | Main content swaps first, then OOB/partial tasks in document order. Regions must be independent. |
| DELETE | Enclosing form fields are excluded. Use `hx-include="closest form"`. |
| History | Back/forward refetches server HTML. Declare one stable `hx-history-elt` shell boundary when pushing URLs. |
| Timeout | Ordinary requests time out after 60 seconds. Use `Stream`, `Suspense`, or `EventStream` for long-lived work, or a local `hx-config` timeout. |
| Queueing | `queue:*` trigger modifiers are errors. Use `hx-sync` with an explicit queue strategy. |
| SSE | `hx-sse:connect` uses one fetch stream. Rendered `Fragment`s are unnamed HTML; explicit targets use validated `<hx-partial>` envelopes. Named `SSEEvent`s are DOM events. |

The preview also rejects `HX-Trigger-After-Swap` and
`HX-Trigger-After-Settle` before send because htmx 4 ignores them. Keep
`HX-Trigger` for receipt-phase events. For post-mutation timing, render escaped
data in the target block and read it from an external
`htmx:before:settle`/`htmx:after:settle` listener.

Stable 4.0.2 uses `htmx:sse:after:connection` when a stream opens.
Beta5 uses `htmx:after:sse:connection`. For code that runs on both versions,
enable `sse_lifecycle` and listen for `chirp:sse:connected` or
`chirp:sse:disconnected` on the connection element.

Managed injection emits the marked policy metadata before core. A self-hosted
v4 app must copy that exact meta tag before its three scripts; `app.check()`
rejects a missing, late, duplicated, or mismatched policy.

## Fail before the browser

The `htmx_compatibility` contract category reports both `ERROR` and `WARNING`.
Every template-drift diagnostic names the selected tier, exact construct,
consequence, remediation, template, and detected line.

An `ERROR` means the selected browser tier cannot safely execute the markup:
managed and manual core would load twice, preview roles are incomplete or
mixed, versions disagree, htmx 4-only attributes are paired with htmx 2,
legacy SSE/WebSocket attributes are paired with htmx 4, or an old event has no
compatibility mapping. Use `hx-ignore` to ignore a subtree. The bare legacy `hx-disable` produces a
contract error. With htmx 4, `hx-disable="this"` disables the control during its request.

Replace `hx-select="unset"` on fragment actions before switching to 4.0.2.
A fragment without an `<unset>` element can leave the primary target empty
even while its out-of-band updates succeed. Scope the navigation selector to
navigation links or select an element present in the fragment.

A `WARNING` identifies migration debt that the provisioned `htmx-2-compat`
extension keeps working temporarily: renamed/removed htmx 2 attributes, old
core lifecycle event names, old config keys, and implicit inheritance. For
example, move an inherited `hx-confirm` to `hx-confirm:inherited` before
removing compatibility mode.

For an inventory of templates and JavaScript, run the upstream 4.0.2 checker
from a Chirp source checkout. It requires Node.js only for this command.

```sh
python scripts/htmx4_upgrade_check.py .
```

Review generated project templates and Python-embedded scripts separately.
Static template checks skip literal code examples and dynamic attribute bundles.

In debug mode, `window.ChirpHtmxDebug.getHtmxCompatibility()` reports configured
and live versions, extension roles, source URLs, duplicates, the declared/live
client policy, and the resulting compatibility state. Request records include
the resolved `hx-sync` owner and strategy. Request headers alone do not prove
the browser version.

## Roll back

Return to the verified baseline and remove htmx 4-only markup:

```python
app = App(AppConfig(htmx=True, htmx_version="2.0.10"))
```

If a layout serves a marked 2.x core, select this pin before upgrading Chirp.
For a legacy SSE page, load the htmx 2 SSE extension and restore its
`hx-ext="sse"`, `sse-connect`, and `sse-swap` attributes. Run `app.check()`
and exercise the rendered page in a browser. The fork supports the explicit
2.0.10 pin through the first minor release series that ships this default,
including its patch releases. Later removal requires a migration notice and a
separate maintainer decision.
