"""Check two boosted-navigation regressions in a disposable Git archive.

From a Chirp checkout, provision the development dependencies with ``uv sync --group dev``.
Run ``uv run python scripts/check_navigation_mutants.py [--revision COMMIT]``.
The selected revision defaults to HEAD. The command uses the current interpreter's
dependencies and tests the tracked source and tests from that revision.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]
RENDER_PLAN = Path("src/chirp/templating/render_plan.py")
CONTRACT = Path("tests/contracts/test_shell_outlet_boosted_navigation.py")
TESTS = {
    "explicit replace": (
        f"{CONTRACT}::test_replace_outlet_recovers_from_inherited_page_content_selection"
    ),
    "registry omission": (
        f"{CONTRACT}::test_registry_omitted_outlet_recovers_from_inherited_selection"
    ),
}
HEADER_ASSERTION = 'assert response.header("HX-Reselect") == "*"'
PASSED = "passed"
SELECTOR_FAILURE = "assert '#page-content' == '*'"
REGISTRY_FAILURE = "assert None == '*'"


class CheckError(Exception):
    """The selected revision or test run missed an expected control."""


class ContractReports:
    def __init__(self) -> None:
        self.outcomes: dict[str, dict[str, str]] = {}
        self.contract_lines = CONTRACT.read_text(encoding="utf-8").splitlines()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        phases = self.outcomes.setdefault(report.nodeid, {})
        if report.when in phases:
            phases[report.when] = "duplicate report"
        elif hasattr(report, "wasxfail"):
            phases[report.when] = "unexpected xfail or xpass"
        elif report.when == "call" and report.failed:
            crash = getattr(report.longrepr, "reprcrash", None)
            message = "unexpected test failure"
            if crash is not None:
                message = crash.message.partition("\n")[0].removeprefix("AssertionError: ")
                if (
                    Path(crash.path).resolve() != CONTRACT.resolve()
                    or not 1 <= crash.lineno <= len(self.contract_lines)
                    or self.contract_lines[crash.lineno - 1].strip() != HEADER_ASSERTION
                ):
                    message = f"other assertion or error: {message}"
            phases[report.when] = message
        else:
            phases[report.when] = report.outcome


def run_pytest_worker(archive: Path, receipt: Path) -> int:
    import pytest

    import chirp

    expected = archive / "src/chirp/__init__.py"
    if Path(chirp.__file__).resolve() != expected:
        raise CheckError(f"pytest imported Chirp from {chirp.__file__}; expected {expected}")

    reports = ContractReports()
    code = pytest.main(
        [
            "-q",
            "-o",
            "addopts=",
            "-p",
            "pytest_asyncio.plugin",
            "-p",
            "no:cacheprovider",
            "--basetemp",
            str(receipt.with_suffix("")),
            *TESTS.values(),
        ],
        plugins=[reports],
    )
    receipt.write_text(json.dumps(reports.outcomes), encoding="utf-8")
    return code


def archive_revision(revision: str, destination: Path) -> str:
    resolve = subprocess.run(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if resolve.returncode:
        raise CheckError(f"cannot resolve Git revision {revision!r} to a commit")
    commit = resolve.stdout.strip()
    with tempfile.TemporaryFile(dir=destination) as exported:
        export = subprocess.run(
            ["git", "archive", "--format=tar", commit],
            cwd=ROOT,
            stdout=exported,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if export.returncode:
            raise CheckError(f"git archive failed for {commit}: {export.stderr.strip()}")
        exported.seek(0)
        with tarfile.open(fileobj=exported) as archive:
            archive.extractall(destination / "source", filter="data")
    return commit


def run_phase(archive: Path, stage: str, expected_explicit: str, expected_registry: str) -> None:
    receipt = archive.parent / f"{stage}.json"
    # The archive's conftest enforces lane-wide collection when a CI lane is set.
    environment = {
        key: value
        for key, value in os.environ.items()
        if key != "CHIRP_CAPABILITY_LANE" and not key.startswith("PYTEST_")
    }
    environment.update(
        PYTHONPATH=str(archive / "src"),
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    process = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--pytest-worker", archive, receipt],
        cwd=archive,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    expected = {
        node: {"setup": PASSED, "call": expected, "teardown": PASSED}
        for node, expected in zip(
            TESTS.values(), (expected_explicit, expected_registry), strict=True
        )
    }
    outcomes = json.loads(receipt.read_text(encoding="utf-8")) if receipt.exists() else {}
    expected_exit = int(any(row["call"] != PASSED for row in expected.values()))
    if process.returncode != expected_exit or outcomes != expected:
        details = [
            f"{name}: expected {expected[node]['call']}, got {outcomes.get(node, '<missing>')}"
            for name, node in TESTS.items()
        ]
        if set(outcomes) - set(expected):
            details.append(f"unexpected nodes: {sorted(set(outcomes) - set(expected))}")
        output = "\n".join((process.stdout + process.stderr).splitlines()[-10:])
        raise CheckError(
            f"{stage}: pytest exited {process.returncode}, expected {expected_exit}\n"
            + "\n".join(details)
            + f"\n{output}"
        )
    print(
        f"{stage}: explicit replace [{expected_explicit}], registry omission [{expected_registry}]",
        flush=True,
    )


def run_mutant(
    archive: Path,
    stage: str,
    before: bytes,
    after: bytes,
    expected_explicit: str,
    expected_registry: str,
) -> None:
    path = archive / RENDER_PLAN
    original = path.read_bytes()
    if original.count(before) != 1:
        raise CheckError(f"{RENDER_PLAN}: {stage} edit requires exactly one match for {before!r}")
    try:
        path.write_bytes(original.replace(before, after))
        run_phase(archive, stage, expected_explicit, expected_registry)
    finally:
        path.write_bytes(original)
        if path.read_bytes() != original:
            raise CheckError(f"{RENDER_PLAN}: could not restore original bytes after {stage}")


def terminate(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", 1)[0],
        epilog="Set up the development dependencies first with 'uv sync --group dev'.",
    )
    parser.add_argument("--revision", default="HEAD", help="tracked Git revision (default: HEAD)")
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, terminate)
    with tempfile.TemporaryDirectory(prefix="chirp-navigation-mutants-") as scratch:
        destination = Path(scratch).resolve()
        commit = archive_revision(args.revision, destination)
        archive = destination / "source"
        print(f"Chirp {commit}", flush=True)
        run_phase(archive, "baseline", PASSED, PASSED)
        run_mutant(
            archive,
            "inherited selector",
            b'response_headers["HX-Reselect"] = "*"',
            b'response_headers["HX-Reselect"] = "#page-content"',
            SELECTOR_FAILURE,
            SELECTOR_FAILURE,
        )
        run_mutant(
            archive,
            "omit-outer-layouts branch",
            b" or bool(config and config.omit_outer_layouts)",
            b"",
            PASSED,
            REGISTRY_FAILURE,
        )
        run_phase(archive, "restored", PASSED, PASSED)
    return 0


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--pytest-worker"]:
            raise SystemExit(run_pytest_worker(Path(sys.argv[2]), Path(sys.argv[3])))
        raise SystemExit(main())
    except (CheckError, OSError, tarfile.TarError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None
