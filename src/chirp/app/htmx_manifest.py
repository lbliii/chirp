"""Frozen internal provisioning records for managed htmx assets."""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal

from chirp.errors import ConfigurationError

HTMX_ROLLBACK_VERSION = "2.0.10"
HTMX_ROLLBACK_SHA256 = "71ea67185bfa8c98c39d31717c6fce5d852370fcdfd129db4543774d3145c0de"
HTMX4_PREVIEW_VERSION = "4.0.0-beta5"
HTMX4_GA_VERSION = "4.0.2"
_CDN = "https://cdn.jsdelivr.net/npm"


@dataclass(frozen=True, slots=True)
class HtmxAsset:
    """One exact browser asset in the managed htmx bundle."""

    role: Literal["core", "compat", "sse"]
    url: str
    sha256: str | None = None


@dataclass(frozen=True, slots=True)
class HtmxClientPolicy:
    """Immutable browser-default contract for one managed htmx tier."""

    no_swap_statuses: tuple[int | str, ...]
    default_timeout_ms: int
    inheritance: Literal["implicit-compat", "explicit"]
    history: Literal["cache", "refetch"]
    oob_order: Literal["oob-first", "main-first"]
    delete_form_data: Literal["implicit", "explicit"]
    queue: Literal["trigger-modifier", "hx-sync"]
    compat_swap_error_responses: bool = False


@dataclass(frozen=True, slots=True)
class HtmxProvisioningManifest:
    """One freeze-time htmx provisioning decision published to runtime readers."""

    enabled: bool
    tier: Literal["disabled", "2-managed", "4-preview"]
    version: str
    assets: tuple[HtmxAsset, ...]
    compatibility_features: tuple[str, ...] = ()
    rollback_version: str = HTMX_ROLLBACK_VERSION
    client_policy: HtmxClientPolicy | None = None


def _asset(
    version: str,
    role: Literal["core", "compat", "sse"],
    path: str,
    sha256: str | None = None,
    asset_prefix: str | None = None,
) -> HtmxAsset:
    url = f"{asset_prefix}/{path}" if asset_prefix else f"{_CDN}/htmx.org@{version}/{path}"
    return HtmxAsset(role=role, url=url, sha256=sha256)


_HTMX4_CLIENT_POLICY = HtmxClientPolicy(
    no_swap_statuses=(204, 304, "5xx"),
    default_timeout_ms=60_000,
    inheritance="implicit-compat",
    history="refetch",
    oob_order="main-first",
    delete_form_data="explicit",
    queue="hx-sync",
    compat_swap_error_responses=True,
)


def _preview_manifest(
    version: str,
    core_sha256: str,
    compat_sha256: str,
    sse_sha256: str,
    asset_prefix: str | None = None,
) -> HtmxProvisioningManifest:
    return HtmxProvisioningManifest(
        enabled=True,
        tier="4-preview",
        version=version,
        assets=(
            _asset(version, "core", "dist/htmx.min.js", core_sha256, asset_prefix),
            _asset(version, "compat", "dist/ext/htmx-2-compat.min.js", compat_sha256, asset_prefix),
            _asset(version, "sse", "dist/ext/hx-sse.min.js", sse_sha256, asset_prefix),
        ),
        compatibility_features=("htmx-2-compat", "native-sse"),
        client_policy=_HTMX4_CLIENT_POLICY,
    )


# Digests cover the exact minified files in each version's htmx.org npm package.
_HTMX4_PREVIEW_MANIFESTS = MappingProxyType(
    {
        HTMX4_PREVIEW_VERSION: _preview_manifest(
            HTMX4_PREVIEW_VERSION,
            "192d2d425dda6834bd15973a10f55940cea217a3a840f3f819ffd16063be9a68",
            "7d7fe881d6ae6d4e661b0113e8504bb15acfc1dc1970f07db109bb20c432e53d",
            "fcc844a52779d8450c1c4796feea8d038943f908b9ee974322c276230e6c86cc",
        ),
        HTMX4_GA_VERSION: _preview_manifest(
            HTMX4_GA_VERSION,
            "fd25ba3fe5e44768756f23862a6daa4f928192199a121e825e882e719bc8aabd",
            "e98eff067af00002b0cd8b37c73e42f8d6a7266df3d3aa4c2874234430db2bf6",
            "650d88a96a017a50ca0e16ffcf8663ca9ebd12a7e2e73ab22086540e5924ce5f",
        ),
    }
)
HTMX4_PREVIEW_PINS = tuple(_HTMX4_PREVIEW_MANIFESTS)


def htmx4_preview_manifest(version: str) -> HtmxProvisioningManifest | None:
    """Resolve a supported htmx 4 pin for managed or self-hosted validation."""
    return _HTMX4_PREVIEW_MANIFESTS.get(version)


def is_htmx4_version(version: str) -> bool:
    """Recognize htmx 4 version declarations, including unsupported variants."""
    lowered = version.strip().lower().lstrip("^~<>= ")
    return lowered == "4" or lowered.startswith(("4.", "4-", "v4"))


def compile_htmx_manifest(
    *, enabled: bool, version: str, asset_prefix: str | None = None
) -> HtmxProvisioningManifest:
    """Compile the configured htmx pin into one immutable runtime truth."""
    if not enabled:
        return HtmxProvisioningManifest(
            enabled=False,
            tier="disabled",
            version=version,
            assets=(),
        )

    preview = htmx4_preview_manifest(version)
    if preview is not None:
        if asset_prefix is not None:
            preview = replace(
                preview,
                assets=tuple(
                    replace(
                        asset,
                        url=f"{asset_prefix}/{asset.url.split(f'/htmx.org@{version}/', 1)[1]}",
                    )
                    for asset in preview.assets
                ),
            )
        return preview

    if is_htmx4_version(version):
        pins = " or ".join(repr(pin) for pin in HTMX4_PREVIEW_PINS)
        msg = (
            f"Unsupported htmx 4 pin {version!r}. "
            f"Use a supported exact pin ({pins}), or roll back to "
            f"the verified baseline {HTMX_ROLLBACK_VERSION!r}."
        )
        raise ConfigurationError(msg)

    # Preserve the pre-existing contract for explicitly selected non-4 pins.
    # The verified rollback pin carries its manifest digest. Other 2.x pins stay
    # digest-free so an app can still point the CDN URL at a version Chirp does
    # not ship.
    core_sha256 = HTMX_ROLLBACK_SHA256 if version == HTMX_ROLLBACK_VERSION else None
    return HtmxProvisioningManifest(
        enabled=True,
        tier="2-managed",
        version=version,
        assets=(_asset(version, "core", "dist/htmx.min.js", core_sha256, asset_prefix),),
    )
