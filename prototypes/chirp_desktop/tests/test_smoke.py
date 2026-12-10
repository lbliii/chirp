"""The windowless service tier renders the fixture and names the check that failed."""

from __future__ import annotations

import os
import platform
import socket
import sys
import sysconfig
from pathlib import Path

import pytest
from chirp_desktop.cli import main, read_project
from chirp_desktop.smoke import (
    FORM_MARKER,
    SmokeError,
    TcpSocket,
    _require_runtime,
    assert_loopback_sockets,
    assert_port_closed,
    directory_bytes,
    exercise_service,
    require_page,
    run_frozen_smoke,
    schema_keys,
    sockets_from_lsof,
    sockets_from_proc_text,
    zip_bytes,
)

REPO = Path(__file__).resolve().parents[3]
FIXTURE = REPO / "prototypes" / "desktop_fixture"
INSPECTOR = REPO / "prototypes" / "csv_inspector"


def test_missing_marker_names_the_page_check() -> None:
    with pytest.raises(
        SmokeError, match=r"^page failed: The page is missing rendered marker"
    ) as caught:
        require_page("<html><body>nope</body></html>")
    assert caught.value.check == "page"


def test_unfrozen_runtime_names_the_frozen_check() -> None:
    with pytest.raises(SmokeError, match=r"^frozen failed:") as caught:
        _require_runtime(
            {
                "frozen": False,
                "gil_enabled": False,
                "pid": 7,
                "import_s": 0.1,
                "listen_s": 0.2,
            },
            require_frozen=True,
            require_gil_off=True,
        )
    assert caught.value.check == "frozen"


def test_enabled_gil_names_the_gil_check() -> None:
    with pytest.raises(SmokeError, match=r"^gil failed:") as caught:
        _require_runtime(
            {
                "frozen": True,
                "gil_enabled": True,
                "pid": 7,
                "import_s": 0.1,
                "listen_s": 0.2,
            },
            require_frozen=True,
            require_gil_off=True,
        )
    assert caught.value.check == "gil"


def test_loopback_sockets_accept_a_local_listener() -> None:
    text = "n127.0.0.1:8000\nTST=LISTEN\nTQR=0\nn127.0.0.1:8000->127.0.0.1:9\nTST=ESTABLISHED\n"
    assert_loopback_sockets(sockets_from_lsof(text))


def test_non_loopback_socket_names_the_loopback_check() -> None:
    sockets = [
        TcpSocket("127.0.0.1", None, "LISTEN"),
        TcpSocket("127.0.0.1", "1.1.1.1", "ESTABLISHED"),
    ]
    with pytest.raises(SmokeError, match=r"^loopback failed: non-loopback connection") as caught:
        assert_loopback_sockets(sockets)
    assert caught.value.check == "loopback"


def test_proc_listen_row_is_loopback() -> None:
    tcp = (
        "sl local_address rem_address st tx rx tr tm retr uid timeout inode\n"
        "0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 "
        "00000000 0 0 12345 1 0 0 0 0\n"
    )
    sockets = sockets_from_proc_text({"12345"}, tcp)
    assert sockets == [TcpSocket("127.0.0.1", "0.0.0.0", "LISTEN")]
    assert_loopback_sockets(sockets)
    tcp6 = (
        "sl local_address rem_address st tx rx tr tm retr uid timeout inode\n"
        "0: 00000000000000000000000001000000:0050 "
        "00000000000000000000000000000000:0000 0A 0:0 0:0 0 0 0 99 1 0 0 0 0\n"
    )
    ipv6 = sockets_from_proc_text({"99"}, "", tcp6)
    assert ipv6[0].local_host == "::1"
    assert ipv6[0].state == "LISTEN"


def test_open_port_names_the_shutdown_check() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    try:
        with pytest.raises(SmokeError, match=r"^shutdown failed:") as caught:
            assert_port_closed("127.0.0.1", port)
        assert caught.value.check == "shutdown"
    finally:
        server.close()


def test_directory_and_zip_sizes(tmp_path: Path) -> None:
    bundle = tmp_path / "Chirp Desktop Smoke"
    bundle.mkdir()
    (bundle / "payload").write_bytes(b"abc")
    assert directory_bytes(bundle) == 3
    assert zip_bytes(bundle) > 0


def test_smoke_refuses_an_entry_project(tmp_path: Path) -> None:
    project = read_project(INSPECTOR)
    with pytest.raises(ValueError, match="entry project"):
        run_frozen_smoke(project, tmp_path / "desktop-smoke.json")


def test_smoke_refuses_a_non_mac_host(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("smoke must not build a bundle on this host")

    monkeypatch.setattr("chirp_desktop.build.build_bundle", refuse)
    with pytest.raises(SystemExit) as caught:
        main(["smoke", "--project", str(FIXTURE), "--output", "desktop-smoke.json"])
    assert caught.value.code == 1
    assert "Darwin" in capsys.readouterr().err


def test_smoke_refuses_a_non_arm64_mac(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("smoke must not build a bundle on this host")

    monkeypatch.setattr("chirp_desktop.build.build_bundle", refuse)
    project = read_project(FIXTURE)
    with pytest.raises(ValueError, match="arm64"):
        run_frozen_smoke(project, tmp_path / "desktop-smoke.json")


def test_smoke_requires_a_free_threaded_build(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    monkeypatch.setattr(sysconfig, "get_config_var", lambda _name: 0)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("smoke must not build a bundle on this host")

    monkeypatch.setattr("chirp_desktop.build.build_bundle", refuse)
    project = read_project(FIXTURE)
    with pytest.raises(ValueError, match="free-threaded"):
        run_frozen_smoke(project, tmp_path / "desktop-smoke.json")


def test_service_serves_a_page_form_and_sse_event(tmp_path: Path) -> None:
    bundle = tmp_path / "Chirp Desktop Smoke"
    bundle.mkdir()
    (bundle / "payload").write_bytes(b"abc")
    report = exercise_service(
        [sys.executable, str(FIXTURE / "service_main.py")],
        app_dir=bundle,
        cwd=FIXTURE,
        env=_service_env(),
        require_frozen=False,
        require_gil_off=sysconfig.get_config_var("Py_GIL_DISABLED") == 1,
    )
    assert report.app_bytes == 3
    assert report.zip_bytes > 0
    assert report.cold_launch_s > 0
    assert report.warm_launch_s > 0
    assert report.idle_rss_bytes > 0
    assert report.rendered_rss_bytes > 0
    assert report.listen_s >= report.import_s
    assert report.frozen is False
    assert list(report.as_json()) == list(schema_keys())
    assert report.as_json()["schema"] == "chirp.desktop-smoke/1"
    if sysconfig.get_config_var("Py_GIL_DISABLED") == 1:
        assert report.gil_enabled is False


def test_missing_page_marker_names_the_page_check_on_a_live_service(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "payload").write_bytes(b"x")
    with pytest.raises(SmokeError, match=r"^page failed:") as caught:
        exercise_service(
            [sys.executable, str(FIXTURE / "service_main.py")],
            app_dir=bundle,
            cwd=FIXTURE,
            env=_service_env(),
            require_frozen=False,
            require_gil_off=False,
            page_marker="not-in-the-page",
        )
    assert caught.value.check == "page"
    assert FORM_MARKER not in str(caught.value)


def _service_env() -> dict[str, str]:
    env = os.environ.copy()
    roots = [
        str(FIXTURE),
        str(REPO / "src"),
        str(REPO / "prototypes" / "chirp_desktop"),
    ]
    existing = env.get("PYTHONPATH")
    if existing:
        roots.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(roots)
    return env
