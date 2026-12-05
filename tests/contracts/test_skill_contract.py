"""Proof for #972 — ``skill_contract`` app.check() category."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from chirp import App, AppConfig
from chirp.contracts.checker import check_hypermedia_surface
from chirp.contracts.rules_skill_contract import (
    SkillContractCheck,
    SkillContractRecord,
    check_skill_contract,
)
from chirp.contracts.types import Severity
from chirp.middleware.auth import AuthConfig, AuthMiddleware
from chirp.skill import Skill, use_skill
from chirp.skill.publish import run_publish_gate
from chirp.skill.smoke import FIXTURE_CORPUS, make_fixture_skill


def _app(tmp_path: Path, *, env: str = "production") -> App:
    return App(
        AppConfig(
            template_dir=str(tmp_path),
            secret_key="test-secret-key-32-bytes-long!!",
            env=env,
            skip_contract_checks=True,
        )
    )


@pytest.mark.issue(972)
class TestSkillContractIssue972:
    def test_missing_signing_key_is_error(self) -> None:
        issues = check_skill_contract(
            [
                SkillContractRecord(
                    name="demo",
                    version="1.0.0",
                    has_signing_key=False,
                    tools=(("add", ()),),
                )
            ],
            scope_registry=frozenset(),
            env="production",
        )
        assert any(
            i.category == "skill_contract"
            and i.severity == Severity.ERROR
            and "signing" in i.message
            for i in issues
        )

    def test_unknown_scope_env_aware(self) -> None:
        record = SkillContractRecord(
            name="hooks",
            version="1.0.0",
            has_signing_key=True,
            tools=(("hook", ("webhook:write",)),),
            public_key="abc",
            content_digest="sha256:" + ("a" * 64),
            manifest_complete=True,
        )
        prod = check_skill_contract(
            [record],
            scope_registry=frozenset({"other:scope"}),
            env="production",
            has_auth_middleware=True,
        )
        assert any(
            i.category == "skill_contract"
            and i.severity == Severity.ERROR
            and "webhook:write" in i.message
            for i in prod
        )
        staging = check_skill_contract(
            [record],
            scope_registry=frozenset({"other:scope"}),
            env="staging",
            has_auth_middleware=True,
        )
        assert any(i.severity == Severity.WARNING for i in staging)
        assert (
            check_skill_contract(
                [record],
                scope_registry=frozenset({"other:scope"}),
                env="development",
                has_auth_middleware=True,
            )
            == []
        )

    def test_scoped_tool_without_auth_middleware_env_aware(self) -> None:
        record = SkillContractRecord(
            name="hooks",
            version="1.0.0",
            has_signing_key=True,
            tools=(("hook", ("webhook:write",)),),
            public_key="abc",
            content_digest="sha256:" + ("a" * 64),
            manifest_complete=True,
        )
        issues = check_skill_contract(
            [record],
            scope_registry=frozenset({"webhook:write"}),
            env="production",
            has_auth_middleware=False,
        )
        assert any(
            i.category == "skill_contract"
            and i.severity == Severity.ERROR
            and "AuthMiddleware" in i.message
            for i in issues
        )

    def test_incomplete_manifest_is_error(self) -> None:
        issues = check_skill_contract(
            [
                SkillContractRecord(
                    name="broken",
                    version="1.0.0",
                    has_signing_key=True,
                    tools=(("add", ()),),
                    public_key="",
                    content_digest="",
                    manifest_complete=False,
                )
            ],
            scope_registry=frozenset(),
            env="development",
        )
        assert any(
            i.category == "skill_contract"
            and i.severity == Severity.ERROR
            and "incomplete" in i.message
            for i in issues
        )

    def test_use_skill_registers_check_and_flags_missing_key(self, tmp_path: Path) -> None:
        app = _app(tmp_path, env="production")
        skill = Skill("demo", version="1.0.0", private_key=None, key_id="demo-1")

        @skill.tool("add", description="Add")
        def add(a: int, b: int) -> int:
            return a + b

        use_skill(app, skill)
        app.freeze()
        result = check_hypermedia_surface(app)
        skill_issues = [i for i in result.issues if i.category == "skill_contract"]
        assert skill_issues
        assert any("signing" in i.message for i in skill_issues)

    def test_healthy_skill_silent(self, tmp_path: Path) -> None:
        app = _app(tmp_path, env="production")
        private = Ed25519PrivateKey.generate()
        skill = Skill("demo", version="1.0.0", private_key=private, key_id="demo-1")

        @skill.tool("add", description="Add")
        def add(a: int, b: int) -> int:
            return a + b

        use_skill(app, skill)
        app.freeze()
        result = check_hypermedia_surface(app)
        assert [i for i in result.issues if i.category == "skill_contract"] == []

    @pytest.mark.parametrize("captured_auth", [False, True])
    @pytest.mark.parametrize("change_live_registry", [False, True], ids=["normal", "after-capture"])
    def test_scoped_skill_checks_registered_middleware(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        captured_auth: bool,
        change_live_registry: bool,
    ) -> None:
        app = _app(tmp_path, env="production")
        app.register_scope("webhook:write")

        async def verify_token(token: str) -> None:
            return None

        auth = AuthMiddleware(AuthConfig(verify_token=verify_token))
        if captured_auth:
            app.add_middleware(auth)

        skill = Skill(
            "hooks", version="1.0.0", private_key=Ed25519PrivateKey.generate(), key_id="hooks-1"
        )

        @skill.tool("hook", scopes=("webhook:write",))
        def hook() -> str:
            return "ok"

        use_skill(app, skill)
        app.freeze()
        if change_live_registry:
            snapshot = app._contract_check_snapshot()
            app._mutable_state.middleware_list[:] = [] if captured_auth else [auth]
            app._mutable_state.middleware_priorities[:] = [] if captured_auth else [0]
            monkeypatch.setattr(App, "_contract_check_snapshot", lambda self: snapshot)

        result = check_hypermedia_surface(app)
        assert not any(issue.category == "plugin_check_error" for issue in result.issues)
        errors = [i for i in result.errors if i.category == "skill_contract"]
        if captured_auth:
            assert errors == []
        else:
            assert len(errors) == 1
            assert "AuthMiddleware" in errors[0].message


@pytest.mark.issue(972)
@pytest.mark.parametrize("change", ["hide_domains", "replace_manifest"])
def test_contract_checks_keep_finalized_manifest(tmp_path: Path, change: str) -> None:
    app = _app(tmp_path)
    skill = Skill(
        "stable", version="1.0.0", private_key=Ed25519PrivateKey.generate(), key_id="test"
    )

    @skill.tool("echo")
    def echo() -> str:
        return "ok"

    use_skill(app, skill)
    app.freeze()
    if change == "hide_domains":
        app._mutable_state.pending_domains.clear()
    else:
        skill._manifest = replace(skill.manifest, content_digest="")

    result = check_hypermedia_surface(app)
    assert not [
        issue
        for issue in result.issues
        if issue.category in {"skill_contract", "plugin_check_error"}
    ]


@pytest.mark.issue(972)
def test_contract_checks_preserve_incomplete_finalized_manifest(tmp_path: Path) -> None:
    app = _app(tmp_path)
    skill = Skill(
        "incomplete", version="1.0.0", private_key=Ed25519PrivateKey.generate(), key_id="test"
    )

    @skill.tool("echo")
    def echo() -> str:
        return "ok"

    use_skill(app, skill)
    # Keep the setup signing declaration but make the domain finalize an incomplete manifest.
    skill._public_key = None
    app.freeze()
    assert not skill.manifest.content_digest
    skill._manifest = replace(
        skill.manifest, public_key="replacement", content_digest="sha256:" + "a" * 64
    )

    result = check_hypermedia_surface(app)
    assert any(
        issue.category == "skill_contract"
        and issue.severity == Severity.ERROR
        and "incomplete" in issue.message
        for issue in result.issues
    )


@pytest.mark.issue(972)
@pytest.mark.parametrize(
    "last_complete", [False, True, None], ids=["incomplete", "complete", "raises"]
)
def test_legacy_domain_manifest_is_frozen_and_last_name_wins(
    tmp_path: Path, last_complete: bool | None
) -> None:
    class LegacyDomain:
        name = "legacy"

        def __init__(self, complete: bool | None) -> None:
            self.reads = 0
            self.value = (
                SimpleNamespace(
                    tools=["echo"],
                    public_key="key",
                    content_digest="sha256:" + "a" * 64 if complete else "",
                )
                if complete is not None
                else None
            )

        @property
        def manifest(self) -> SimpleNamespace:
            self.reads += 1
            if self.value is None:
                raise ValueError("private failure text")
            return self.value

        def assemble_manifest(self) -> SimpleNamespace:
            return self.manifest

    app = _app(tmp_path)
    first = LegacyDomain(None)
    last = LegacyDomain(last_complete)
    app.register_domain(first)
    app.register_domain(last)
    app.set_contract_check_data(
        "skills",
        ({"name": "legacy", "version": "1", "has_signing_key": True, "tools": (("echo", ()),)},),
    )
    app.register_contract_check(SkillContractCheck(app))
    app.set_contract_check_data("_skill_contract_registered", True)
    fixture = make_fixture_skill()
    use_skill(app, fixture)
    app.freeze()
    assert first.reads == 0
    assert last.reads == 1
    if last.value is not None:
        last.value.content_digest = "" if last_complete else "sha256:" + "b" * 64

    result = check_hypermedia_surface(app)
    legacy_errors = [
        issue
        for issue in result.errors
        if issue.category == "skill_contract" and "legacy" in issue.message
    ]
    assert bool(legacy_errors) == (last_complete is False)
    if legacy_errors:
        assert "incomplete" in legacy_errors[0].message
    failures = [issue for issue in result.issues if issue.category == "plugin_check_error"]
    if last_complete is None:
        assert len(failures) == 1
        assert "ValueError" in failures[0].message
        assert "private failure text" not in str(failures[0])
    else:
        assert failures == []

    receipt = run_publish_gate(app, FIXTURE_CORPUS[:1])
    assert receipt.stages[1].passed
    assert [manifest["name"] for manifest in receipt.manifests] == [fixture.name]
    assert last.reads == 1
