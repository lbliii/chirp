"""The release script chooses Developer ID or ad-hoc signing from secrets."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "script" / "macos_release.sh"
SECRET_NAMES = (
    "MACOS_CERT_P12_BASE64",
    "MACOS_CERT_PASSWORD",
    "APPLE_API_KEY_ID",
    "APPLE_API_ISSUER_ID",
    "APPLE_API_KEY_P8_BASE64",
)


def _env(values: dict[str, str]) -> dict[str, str]:
    env = os.environ.copy()
    for name in SECRET_NAMES:
        env.pop(name, None)
    env.update(values)
    return env


def _decide(values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), "decide"],
        check=False,
        capture_output=True,
        text=True,
        env=_env(values),
    )


def test_decide_is_adhoc_when_apple_secrets_are_absent() -> None:
    result = _decide({})
    assert result.returncode == 0
    assert result.stdout.strip() == "adhoc"


def test_decide_is_signed_when_all_apple_secrets_are_present() -> None:
    result = _decide(dict.fromkeys(SECRET_NAMES, "present"))
    assert result.returncode == 0
    assert result.stdout.strip() == "signed"


def test_decide_refuses_a_partial_secret_set() -> None:
    result = _decide({"MACOS_CERT_P12_BASE64": "present"})
    assert result.returncode == 1
    assert "Some Apple secrets are set" in result.stderr
    assert result.stdout.strip() == ""
