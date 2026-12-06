"""Proof for #970 — use_skill mounts tools; skill.tool wraps Envelope; Manifest round-trip."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from typing import Any
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from chirp import App
from chirp.contracts.rules_skill_contract import SkillContractCheck, SkillContractRecord
from chirp.skill import (
    Envelope,
    Manifest,
    Skill,
    assemble_manifest,
    use_skill,
    verify_envelope,
)


def _keypair() -> tuple[Ed25519PrivateKey, bytes]:
    private = Ed25519PrivateKey.generate()
    return private, private.public_key().public_bytes_raw()


def test_description_exposes_safe_snapshot_before_and_after_freeze() -> None:
    private, public = _keypair()
    skill = Skill("demo", version="1.0", private_key=private, key_id="key")

    @skill.tool("first", scopes=("read", "write"))
    def first() -> str:
        return "ok"

    @skill.tool("second")
    def second() -> str:
        return "ok"

    before = skill.description
    assert isinstance(before, SkillContractRecord)
    assert (before.name, before.version) == ("demo", "1.0")
    assert before.tools == (("first", ("read", "write")), ("second", ()))
    assert before.has_signing_key
    assert (before.public_key, before.content_digest, before.manifest_complete) == ("", "", None)
    with pytest.raises((FrozenInstanceError, AttributeError)):
        before.name = "changed"  # type: ignore[misc]  # Exercise the frozen boundary.
    with pytest.raises(AttributeError):
        skill.description = before  # type: ignore[misc]  # Exercise the read-only boundary.

    app = App()
    use_skill(app, skill)
    app.freeze()
    after = skill.description
    assert after.tools == before.tools
    assert after.public_key == skill.manifest.public_key
    assert after.content_digest == skill.manifest.content_digest
    assert after.manifest_complete is True
    assert before.content_digest == ""  # The earlier snapshot remains unchanged.

    verifier = Skill("verifier", version="1.0", key_id="key", public_key=public)

    @verifier.tool("verify")
    def verify() -> str:
        return "ok"

    assert not verifier.description.has_signing_key
    verifier_app = App()
    use_skill(verifier_app, verifier)
    verifier_app.freeze()
    assert not verifier.description.has_signing_key
    assert verifier.description.manifest_complete is True


def test_use_skill_registers_the_public_description() -> None:
    class DescribedSkill(Skill):
        def __getattribute__(self, name: str) -> Any:
            if name == "_private_key" and object.__getattribute__(self, "guard_key"):
                raise AssertionError("mount must not read private key material")
            return super().__getattribute__(name)

        @property
        def description(self) -> SkillContractRecord:
            return replace(super().description, version="from-description")

    private, _ = _keypair()
    skill = DescribedSkill("demo", version="1.0", private_key=private, key_id="key")
    skill.guard_key = False

    @skill.tool("echo")
    def echo() -> str:
        return "ok"

    skill.guard_key = True
    app = App()
    use_skill(app, skill)
    record = app._contract_check_snapshot().extras["skills"][0]
    assert record.version == "from-description"


def test_use_skill_appends_declarations_and_registers_one_check() -> None:
    first = Skill("first", version="1.0", key_id="first")
    second = Skill("second", version="2.0", key_id="second")

    def handler() -> str:
        return "ok"

    first.tool("first_tool")(handler)
    second.tool("second_tool")(handler)

    app = App()
    with (
        patch.object(
            App, "get_contract_check_data", autospec=True, side_effect=App.get_contract_check_data
        ) as lookup,
        patch.object(
            App, "register_contract_check", autospec=True, side_effect=App.register_contract_check
        ) as register,
    ):
        use_skill(app, first)
        use_skill(app, second)

    assert {call.args[1] for call in lookup.call_args_list} == {
        "skills",
        "_skill_contract_registered",
    }
    assert app.get_contract_check_data("skills") == (first.description, second.description)
    assert [type(call.args[1]) for call in register.call_args_list] == [SkillContractCheck]


@pytest.mark.issue(970)
class TestSkillPackageIssue970:
    def test_use_skill_mounts_tools_and_tool_returns_envelope(self) -> None:
        private, public = _keypair()
        skill = Skill(
            "demo",
            version="1.0.0",
            private_key=private,
            key_id="demo-key-1",
            public_key=public,
        )

        @skill.tool("add", description="Add two integers")
        def add(a: int, b: int) -> int:
            return a + b

        app = App()

        @app.route("/")
        def index() -> str:
            return "ok"

        use_skill(app, skill)
        assert len(app._pending_tools) == 1
        assert app._pending_tools[0].name == "add"

        app._ensure_frozen()
        assert "add" in app.tools

        import asyncio

        result = asyncio.run(app.tools.call_tool("add", {"a": 2, "b": 3}))
        assert isinstance(result, Envelope)
        assert result.payload == 5
        assert result.skill == "demo"
        assert result.version == "1.0.0"
        assert result.tool == "add"
        assert result.key_id == "demo-key-1"
        assert verify_envelope(result, public) is True

    def test_manifest_serializes_round_trip(self) -> None:
        private, public = _keypair()
        skill = Skill(
            "weather",
            version="0.2.1",
            private_key=private,
            key_id="wx-1",
            public_key=public,
            provider_keys=("OPENWEATHER_API_KEY",),
        )

        @skill.tool("forecast", description="Get a forecast")
        def forecast(city: str) -> dict[str, str]:
            return {"city": city, "summary": "clear"}

        manifest = skill.assemble_manifest()
        assert isinstance(manifest, Manifest)
        assert manifest.name == "weather"
        assert manifest.version == "0.2.1"
        assert manifest.tools == ("forecast",)
        assert manifest.provider_keys == ("OPENWEATHER_API_KEY",)
        assert manifest.content_digest.startswith("sha256:")
        assert manifest.public_key  # non-empty encoded key

        wire = manifest.to_dict()
        # JSON round-trip exercises serializability.
        restored = Manifest.from_dict(json.loads(json.dumps(wire)))
        assert restored == manifest

        # assemble_manifest helper agrees with Skill.assemble_manifest.
        assert (
            assemble_manifest(
                name="weather",
                version="0.2.1",
                tools=("forecast",),
                public_key=public,
                provider_keys=("OPENWEATHER_API_KEY",),
            )
            == manifest
        )
