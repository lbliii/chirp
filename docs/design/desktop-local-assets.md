# Self-hosted htmx and Alpine for desktop

Status: design for [chirp#1103](https://github.com/lbliii/chirp/issues/1103).
Not fully implemented. [chirp#1110](https://github.com/lbliii/chirp/issues/1110)
already landed a same-origin prefix for managed htmx. Alpine, CSP, and
Chirp-served bytes are still open.

## Already shipped (#1110)

`AppConfig.htmx_asset_prefix` (`src/chirp/config.py`) is a root-relative
directory. `htmx_manifest._asset` uses it instead of
`https://cdn.jsdelivr.net/npm` when it is set. The default is still the
CDN. Chirp does not serve the files; the app must. The prefix is validated
as a same-origin path with no query, fragment, or `..`.

The desktop prototype (`prototypes/chirp_desktop/chirp_desktop/assets.py`)
uses that prefix for htmx 4.0.2 only. `prepare_assets` checks the vendored
bytes against the manifest `sha256`, mounts `StaticFiles` at
`/_desktop/assets/htmx-4.0.2`, and binds `htmx_asset_prefix`. Any other
htmx version raises. Alpine is untouched. `desktop_htmx()` is still
registered for old templates. CSP still allows jsDelivr and unpkg
(`middleware/security_headers.py`, `middleware/csp_nonce.py`,
`app/compiler.py`).

So an offline window that uses Alpine, or htmx 2.0.10, still requests the
CDN. An app that sets the prefix and forgets to mount the files gets a
404, not a startup error.

## Remaining decision

Keep `htmx_asset_prefix` for apps that host their own copy. Do not replace
it.

Add `AppConfig.managed_assets = "cdn" | "bundle"`. Default `"cdn"`, which
is today's behavior including CSP.

`"bundle"`:

1. Chirp serves every pinned managed file from the wheel under
   `/_chirp/assets/`. That is htmx 2.0.10, htmx 4.0.2, the extensions the
   manifest already names, Alpine, `@alpinejs/csp`, and the plugins
   `server/alpine.py` can emit. Hashes are the `sha256` values already on
   the htmx assets, plus the same field for Alpine (add it; Alpine has
   none today).
2. Startup fails if a file is missing or the hash does not match. The
   error names the asset. Do not fall back to the CDN.
3. Managed htmx tags use `/_chirp/assets/...` unless `htmx_asset_prefix`
   is also set. Both set is a `ConfigurationError`: one owner of the URL.
   Alpine grows the same rule, not a second CDN constant left behind.
4. CSP in this mode does not mention jsDelivr or unpkg. `script-src` is
   `'self'` plus the nonce. A response that still contains either host,
   including the CSP header, fails a test.
5. Static responses use the existing static-file behavior: ETag,
   conditional GET, long cache.

`chirp check` grows a desktop profile that flags a literal external script
URL in templates, in the style of `contracts/rules_alpine_cdn.py` and
`rules_htmx_compatibility.py`. Managed tags are Chirp's. The rule is for
URLs an author wrote.

When `"bundle"` covers htmx 4.0.2 and Alpine, delete `prepare_assets` and
`desktop_htmx()`. The prototype template loses the conditional. The wheel
files replace `package:vendor/htmx-4.0.2` in the desktop build's resource
list. Do that in the implementation PR after the tests below, not as a
partial deletion while Alpine still needs the CDN.

`python app.py` does not set `managed_assets`. CDN URLs stay. Snapshot one
htmx tag and one Alpine tag so the default cannot flip.

## Why not only the prefix

The prefix answers "where is the URL". Desktop mode also needs "the bytes
are in the app, the hash matches, and the CSP does not name a CDN". Those
three are one setting because Chirp already chooses the versions and
injects the tags. A PyInstaller `datas` line per asset will drift when the
manifest gains an extension.

[chirp#688](https://github.com/lbliii/chirp/issues/688) should use
`managed_assets`, not a third copy of the files.

## Tests

- `"bundle"`, htmx 2 and htmx 4, the SSE extension, and Alpine: render with
  outbound network blocked. The packaged smoke in
  [desktop-frozen-smoke.md](desktop-frozen-smoke.md) repeats it once that
  harness exists.
- No body or CSP header contains `cdn.jsdelivr.net` or `unpkg.com`.
- A tampered wheel file fails startup and names the asset.
- `htmx_asset_prefix` together with `"bundle"` is a configuration error.
- `"cdn"` still emits the current jsDelivr URLs.
