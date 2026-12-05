"""End-to-end fail-loud provisioning contracts for htmx 4 preview (#545)."""

from pathlib import Path

import pytest

from chirp import App, AppConfig, Template
from chirp.app.htmx_manifest import (
    HTMX4_GA_VERSION,
    HTMX4_PREVIEW_VERSION,
    compile_htmx_manifest,
)
from chirp.contracts import check_hypermedia_surface
from chirp.contracts.rules_htmx_compatibility import check_htmx_compatibility
from chirp.contracts.types import Severity

pytestmark = pytest.mark.issue(545)


def _preview_bundle(
    *,
    version: str = HTMX4_PREVIEW_VERSION,
    order: tuple[str, ...] = ("core", "compat", "sse"),
) -> str:
    sources = {
        "core": "/assets/htmx.js",
        "compat": "/assets/htmx-2-compat.js",
        "sse": "/assets/hx-sse.js",
    }
    policy = (
        '<meta name="htmx-config" '
        'content=\'{"noSwap":[204,304,"5xx"],"defaultTimeout":60000,'
        '"compat":{"swapErrorResponseCodes":true}}\' '
        'data-chirp="htmx-config" data-chirp-htmx-tier="4-preview" '
        f'data-chirp-htmx-version="{version}">'
    )
    return policy + "".join(
        (
            f'<script src="{sources[role]}" '
            f'data-chirp="{"htmx" if role == "core" else "htmx-extension"}" '
            + (
                'data-chirp-htmx-role="core" '
                if role == "core"
                else f'data-chirp-htmx-extension="{role}" '
            )
            + 'data-chirp-htmx-tier="4-preview" '
            + f'data-chirp-htmx-version="{version}"></script>'
        )
        for role in order
    )


def _preview_manifest():
    return compile_htmx_manifest(enabled=True, version=HTMX4_PREVIEW_VERSION)


@pytest.mark.parametrize("version", [HTMX4_PREVIEW_VERSION, HTMX4_GA_VERSION])
def test_complete_marked_self_hosted_preview_bundle_passes(version: str) -> None:
    disabled = compile_htmx_manifest(enabled=False, version="2.0.10")
    assert (
        check_htmx_compatibility({"layout.html": _preview_bundle(version=version)}, disabled) == []
    )


def test_missing_duplicate_mismatched_and_misordered_assets_are_errors() -> None:
    sources = {
        "missing.html": _preview_bundle(order=("core",)),
        "duplicate.html": _preview_bundle(order=("core", "compat", "compat", "sse")),
        "order.html": _preview_bundle(order=("compat", "core", "sse")),
        "version.html": _preview_bundle().replace(HTMX4_PREVIEW_VERSION, "4.0.0-beta6"),
        "role.html": _preview_bundle().replace(
            'src="/assets/htmx-2-compat.js"',
            'src="/assets/hx-sse.js"',
            1,
        ),
    }
    issues = check_htmx_compatibility(sources, _preview_manifest())

    assert issues
    assert all(issue.category == "htmx_compatibility" for issue in issues)
    assert all(issue.severity is Severity.ERROR for issue in issues)
    messages = "\n".join(issue.message for issue in issues)
    assert "missing the 'compat' script" in messages
    assert "declares 2 'compat' scripts" in messages
    assert "out of order" in messages
    assert "4.0.0-beta6" in messages
    assert "source is the 'sse' asset" in messages
    assert all(issue.template in sources for issue in issues)


def test_self_hosted_preview_policy_is_required_exact_and_before_core() -> None:
    disabled = compile_htmx_manifest(enabled=False, version="2.0.10")
    complete = _preview_bundle()
    scripts = complete[complete.index("<script") :]
    policy = complete[: complete.index("<script")]
    sources = {
        "missing.html": scripts,
        "mismatch.html": complete.replace("60000", "0", 1),
        "order.html": scripts + policy,
    }
    issues = check_htmx_compatibility(sources, disabled)
    messages = "\n".join(issue.message for issue in issues)
    assert "missing its htmx-config policy" in messages
    assert "disagrees with Chirp's accepted defaults" in messages
    assert "appears after a preview script" in messages

    with_extra = complete.replace('{"noSwap"', '{"logAll":false,"noSwap"', 1)
    assert check_htmx_compatibility({"extra.html": with_extra}, disabled) == []


def test_managed_injection_rejects_unmarked_manual_core() -> None:
    sources = {
        "layout.html": '<script src="/assets/htmx.min.js"></script>',
    }
    issues = check_htmx_compatibility(sources, _preview_manifest())
    assert any("would load twice" in issue.message for issue in issues)


def test_version_specific_sse_markup_is_checked() -> None:
    stable = compile_htmx_manifest(enabled=True, version="2.0.10")
    stable_issues = check_htmx_compatibility(
        {"page.html": '<div hx-sse:connect="/events"></div>'},
        stable,
    )
    assert any("'hx-sse:connect'" in issue.message for issue in stable_issues)

    preview_issues = check_htmx_compatibility(
        {"page.html": '<div sse-connect="/events" sse-swap="message"></div>'},
        _preview_manifest(),
    )
    assert any("'sse-connect'" in issue.message for issue in preview_issues)


def _app(
    tmp_path: Path,
    template: str,
    *,
    htmx: bool = True,
    version: str = HTMX4_PREVIEW_VERSION,
) -> App:
    (tmp_path / "page.html").write_text(template, encoding="utf-8")
    app = App(
        AppConfig(
            htmx=htmx,
            htmx_version=version,
            skip_contract_checks=True,
            template_dir=tmp_path,
        )
    )

    @app.route("/")
    def index():
        return Template("page.html")

    return app


@pytest.mark.parametrize("debug", [False, True])
def test_incomplete_manual_bundle_reaches_real_app_check(tmp_path: Path, debug: bool) -> None:
    template = """<html><body>
<script src="/htmx.js" data-chirp="htmx"
  data-chirp-htmx-tier="4-preview"
  data-chirp-htmx-version="4.0.0-beta5"></script>
</body></html>"""
    (tmp_path / "page.html").write_text(template, encoding="utf-8")
    app = App(
        AppConfig(
            debug=debug,
            htmx=True,
            htmx_version=HTMX4_PREVIEW_VERSION,
            skip_contract_checks=True,
            template_dir=tmp_path,
        )
    )

    @app.route("/")
    def index():
        return Template("page.html")

    issues = [
        issue
        for issue in check_hypermedia_surface(app).issues
        if issue.category == "htmx_compatibility"
    ]
    assert issues
    assert all(issue.severity is Severity.ERROR for issue in issues)
    assert any("missing the 'compat' script" in issue.message for issue in issues)
    assert all(issue.template == "page.html" for issue in issues)


def test_managed_preview_without_manual_scripts_is_clean(tmp_path: Path) -> None:
    app = _app(tmp_path, '<html><body><button hx-get="/">Load</button></body></html>')
    categories = {issue.category for issue in check_hypermedia_surface(app).issues}
    assert "htmx_compatibility" not in categories


@pytest.mark.parametrize("managed", [False, True])
def test_ga_manual_bundle_checks_exact_pin_at_real_app_entrypoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], managed: bool
) -> None:
    manifest = compile_htmx_manifest(enabled=True, version=HTMX4_GA_VERSION)
    bundle = _preview_bundle(version=HTMX4_GA_VERSION)
    for asset, local in zip(
        manifest.assets,
        ("/assets/htmx.js", "/assets/htmx-2-compat.js", "/assets/hx-sse.js"),
        strict=True,
    ):
        bundle = bundle.replace(local, asset.url)
    page = f"<html><head>{bundle}</head><body></body></html>"

    _app(tmp_path, page, htmx=managed, version=HTMX4_GA_VERSION).check()
    capsys.readouterr()

    mixed = page.replace(
        f"htmx.org@{HTMX4_GA_VERSION}/dist/ext/hx-sse",
        f"htmx.org@{HTMX4_PREVIEW_VERSION}/dist/ext/hx-sse",
    )
    with pytest.raises(SystemExit, match="1"):
        _app(tmp_path, mixed, htmx=managed, version=HTMX4_GA_VERSION).check()
    output = capsys.readouterr().out
    assert "page.html" in output
    assert "exact preview pin '4.0.2'" in output
    assert "URL pin is '4.0.0-beta5'" in output


@pytest.mark.parametrize("managed", [False, True])
def test_preview_cdn_paths_match_script_roles(managed: bool) -> None:
    version = HTMX4_GA_VERSION
    manifest = compile_htmx_manifest(enabled=managed, version=version)
    bundle = _preview_bundle(version=version).replace("/assets/htmx-2-compat.js", "/custom.js")
    accepted = [
        "/custom.js",
        f"https://cdn.jsdelivr.net/npm/htmx.org@{version}/dist/ext/htmx-2-compat.min.js?build=1",
        f"https://unpkg.com/htmx.org@{version}/dist/ext/htmx-2-compat.js#compat",
    ]
    for compatible_url in accepted:
        assert (
            check_htmx_compatibility(
                {"layout.html": bundle.replace("/custom.js", compatible_url)}, manifest
            )
            == []
        )

    invalid = [
        f"https://cdn.jsdelivr.net/npm/htmx.org@{version}/dist/ext/fake-compat.min.js",
        f"https://unpkg.com/htmx.org@{version}/wrong/htmx-2-compat.min.js?build=1",
    ]
    for invalid_url in invalid:
        issues = check_htmx_compatibility(
            {"layout.html": bundle.replace("/custom.js", invalid_url)}, manifest
        )
        assert len(issues) == 1
        assert issues[0].severity is Severity.ERROR
        assert "must use CDN file 'dist/ext/htmx-2-compat.min.js'" in issues[0].message


@pytest.mark.parametrize(
    ("file", "attribute", "message"),
    [
        ("htmx.js", "defer", "parser-blocking classic script"),
        ("htmx.js", 'async="false"', "parser-blocking classic script"),
        ("htmx.js", 'type="module"', "parser-blocking classic script"),
        ("htmx-2-compat.js", "async", "'compat' script must load in document order"),
        ("hx-sse.js", "async", "'sse' script must load in document order"),
    ],
)
def test_ga_manual_bundle_rejects_script_execution_race(
    file: str, attribute: str, message: str
) -> None:
    disabled = compile_htmx_manifest(enabled=False, version="2.0.10")
    for version in (HTMX4_GA_VERSION, HTMX4_PREVIEW_VERSION):
        markup = _preview_bundle(version=version).replace(
            f'<script src="/assets/{file}"', f'<script {attribute} src="/assets/{file}"'
        )
        issues = check_htmx_compatibility({"layout.html": markup}, disabled)
        if version == HTMX4_PREVIEW_VERSION:
            assert issues == []
        else:
            assert len(issues) == 1
            assert issues[0].severity is Severity.ERROR
            assert message in issues[0].message


def test_ga_manual_bundle_accepts_blocking_core_with_deferred_companions() -> None:
    manifest = compile_htmx_manifest(enabled=True, version=HTMX4_GA_VERSION)
    markup = (
        _preview_bundle(version=HTMX4_GA_VERSION)
        .replace(
            '<script src="/assets/htmx-2-compat.js"', '<script defer src="/assets/htmx-2-compat.js"'
        )
        .replace('<script src="/assets/hx-sse.js"', '<script defer src="/assets/hx-sse.js"')
    )
    assert check_htmx_compatibility({"layout.html": markup}, manifest) == []


def test_managed_ga_rejects_complete_beta_override(tmp_path: Path) -> None:
    page = f"<html><head>{_preview_bundle()}</head><body></body></html>"
    app = _app(tmp_path, page, version=HTMX4_GA_VERSION)

    issues = [
        issue
        for issue in check_hypermedia_surface(app).issues
        if issue.category == "htmx_compatibility"
    ]
    assert len(issues) == 4
    assert all(issue.severity is Severity.ERROR and "4.0.2" in issue.message for issue in issues)


def test_self_hosted_ga_requires_declared_pin_on_core_and_extensions() -> None:
    disabled = compile_htmx_manifest(enabled=False, version="2.0.10")
    bundle = _preview_bundle(version=HTMX4_GA_VERSION)
    version_marker = f' data-chirp-htmx-version="{HTMX4_GA_VERSION}"'
    missing_core_pin = bundle.replace(
        "/assets/htmx.js", "https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.js"
    )
    missing_core_pin = missing_core_pin.replace(version_marker, "", 2)
    missing_sse_pin = bundle.removesuffix(f"{version_marker}></script>") + "></script>"
    unpinned_url = bundle.replace(
        "/assets/hx-sse.js", "https://cdn.jsdelivr.net/npm/htmx.org/dist/ext/hx-sse.js"
    )
    issues = check_htmx_compatibility(
        {"core.html": missing_core_pin, "sse.html": missing_sse_pin, "cdn.html": unpinned_url},
        disabled,
    )
    assert any(
        issue.template == "core.html" and "Set data-chirp-htmx-version on core" in issue.message
        for issue in issues
    )
    assert any(
        issue.template == "sse.html" and "marker is None" in issue.message for issue in issues
    )
    assert any(
        issue.template == "cdn.html" and "needs a version-pinned CDN URL" in issue.message
        for issue in issues
    )


@pytest.mark.parametrize(
    ("version", "sse_event", "ws_event", "alternate_sse_event", "alternate_ws_event"),
    [
        (
            HTMX4_PREVIEW_VERSION,
            "htmx:after:sse:message",
            "htmx:before:ws:request",
            "htmx:sse:after:message",
            "htmx:ws:before:message:outgoing",
        ),
        (
            HTMX4_GA_VERSION,
            "htmx:sse:after:message",
            "htmx:ws:before:message:outgoing",
            "htmx:after:sse:message",
            "htmx:before:ws:request",
        ),
    ],
)
@pytest.mark.parametrize("managed", [False, True])
def test_sse_and_websocket_remediation_uses_selected_event_dialect(
    version: str,
    sse_event: str,
    ws_event: str,
    alternate_sse_event: str,
    alternate_ws_event: str,
    managed: bool,
) -> None:
    manifest = compile_htmx_manifest(enabled=managed, version=version)
    bundle = "" if managed else _preview_bundle(version=version)
    legacy = """
    <script>document.addEventListener("htmx:sseMessage", listener)</script>
    <div hx-on:htmx:wsBeforeSend="listener(event)"></div>
    """
    alternate = f"""
    <script>document.addEventListener("{alternate_sse_event}", listener)</script>
    <div hx-on:{alternate_ws_event}="listener(event)"></div>
    """
    current = alternate.replace(alternate_sse_event, sse_event).replace(
        alternate_ws_event, ws_event
    )
    for markup in (legacy, alternate):
        issues = check_htmx_compatibility({"page.html": bundle + markup}, manifest)
        assert len(issues) == 2
        assert all(issue.severity is Severity.ERROR for issue in issues)
        assert any(f"listen for '{sse_event}'" in issue.message for issue in issues)
        assert any(f"listen for '{ws_event}'" in issue.message for issue in issues)
    assert check_htmx_compatibility({"page.html": bundle + current}, manifest) == []
