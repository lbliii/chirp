# Self-hosted htmx and Alpine for desktop

Status: shipped for [chirp#1103](https://github.com/lbliii/chirp/issues/1103).

`AppConfig.managed_assets` is `"cdn"` or `"bundle"`. The default `"cdn"` keeps
the previous jsDelivr and unpkg script URLs, including CSP. `"bundle"` serves
the pinned files from the package at `/_chirp/assets/`, checks each catalog
file's sha256 at startup, and omits those hosts from CSP. A missing or
tampered file fails startup and names the asset. There is no CDN fallback.

`htmx_asset_prefix` remains the setting for an app that hosts its own copy.
Setting it together with `"bundle"` is a configuration error.

The catalog is htmx 2.0.10, htmx 4.0.2, htmx 4.0.0-beta5, the extensions those
pins already name, `htmx-ext-sse@2.2.2` for the htmx 2 layouts, Alpine 3.15.8,
`@alpinejs/csp`, and the mask, intersect, and focus plugins. Provenance is
`src/chirp/managed_assets/PROVENANCE.md`.

`chirp check --profile desktop` reports literal external script URLs in
templates. The default check does not run that rule.

The desktop host calls `enable_bundled_assets`, which sets `"bundle"` unless
`htmx_asset_prefix` is already set. `python app.py` does not. The windowless
smoke fetches `/_chirp/assets/htmx.org@4.0.2/...`. A frozen `.app` run stays
with the desktop smoke harness.

[chirp#1110](https://github.com/lbliii/chirp/issues/1110) remains the
prefix-only path. [chirp#688](https://github.com/lbliii/chirp/issues/688)
should use `managed_assets` rather than a third copy of the files.
