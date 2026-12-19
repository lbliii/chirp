"""Run Chirp's local contract check on an explicitly trusted application."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG = ".chirp-verify.json"
TRUST_ROOT = "CHIRP_VERIFY_TRUST_ROOT"
APP_IMPORT = re.compile(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*:[a-zA-Z_]\w*", re.ASCII)
TIMEOUT = 20
REPORT_LIMIT = 3_000


class VerificationError(Exception):
    """Report one actionable verification failure."""


def find_config(cwd: Path, trusted_root: Path) -> Path | None:
    """Stop at the nearest worktree boundary, including linked worktrees."""
    for directory in (cwd, *cwd.parents):
        config = directory / CONFIG
        if config.is_file() or config.is_symlink():
            return config
        if directory == trusted_root or (directory / ".git").exists():
            break
    return None


def load_config(config: Path) -> tuple[str, bool]:
    if config.is_symlink() or not config.is_file():
        raise VerificationError(f"{CONFIG} must be a regular file, not a symlink.")
    with config.open("rb") as handle:
        raw = handle.read(16_385)
    if len(raw) > 16_384:
        raise VerificationError(f"{CONFIG} exceeds 16 KiB.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise VerificationError(f"Invalid {CONFIG}: {exc}") from exc
    if not isinstance(data, dict) or data.keys() - {"app", "warnings_as_errors"}:
        raise VerificationError(f"{CONFIG} accepts app and optional warnings_as_errors only.")
    app = data.get("app")
    strict = data.get("warnings_as_errors", False)
    if not isinstance(app, str) or APP_IMPORT.fullmatch(app) is None:
        raise VerificationError("app must be a Python import of the form package.module:app.")
    if not isinstance(strict, bool):
        raise VerificationError("warnings_as_errors must be a JSON boolean.")
    return app, strict


def verify(config: Path) -> str:
    app, strict = load_config(config)
    search = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute())
    binary = shutil.which("chirp", path=search)
    if binary is None:
        raise VerificationError(
            "Chirp is not on the hook's PATH. Activate the project environment."
        )
    args = [binary, "check", app, "--coverage"]
    if strict:
        args.append("--warnings-as-errors")
    # Use the installed interpreter/entrypoint, and add only the chosen project
    # to PYTHONPATH. This intentionally imports trusted project code; no shell,
    # dependency installation, request, server launch, or deploy is initiated.
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    env.update(PYTHONPATH=str(config.parent), PYTHONDONTWRITEBYTECODE="1")
    with tempfile.TemporaryFile() as out:
        try:
            # The command and switches are fixed; app is a validated import in the trusted project.
            result = subprocess.run(  # noqa: S603
                args,
                cwd=config.parent,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise VerificationError(f"chirp check timed out after {TIMEOUT}s.") from exc
        out.seek(max(0, out.tell() - REPORT_LIMIT))
        detail = out.read(REPORT_LIMIT).decode(errors="replace").strip()
    if result.returncode:
        raise VerificationError(f"chirp check failed (exit {result.returncode}).\n{detail}")
    return detail or "Chirp contract checks passed."


def stop() -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or payload.get("hook_event_name") != "Stop":
            return 0
        retry = payload.get("stop_hook_active")
        cwd = Path(payload["cwd"])
        if not isinstance(retry, bool) or not cwd.is_absolute() or not cwd.is_dir():
            return 0
        cwd = cwd.resolve()
    except KeyError, TypeError, ValueError, OSError, RuntimeError:
        return 0  # Not a valid Stop event from an agent client.
    try:
        trust = Path(os.environ.get(TRUST_ROOT, ""))
        if not trust.is_absolute():
            return 0  # Neither a repo file nor plugin installation grants import permission.
        trusted_root = trust.resolve()
        if not cwd.is_relative_to(trusted_root):
            return 0
        config = find_config(cwd, trusted_root)
        if config is not None and config.parent == trusted_root:
            verify(config)
    except (VerificationError, OSError, ValueError, RuntimeError) as exc:
        note = str(exc)[:REPORT_LIMIT]
        if retry:
            sys.stdout.write(
                json.dumps({"systemMessage": f"Chirp still did not pass after one retry. {note}"})
                + "\n"
            )
            return 0
        sys.stderr.write(
            f"Chirp contract verification failed. Inspect or report the diagnostic:\n{note}\n"
        )
        return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hook", action="store_true", help="Read a Stop event from stdin")
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="Exact project root for a manual check"
    )
    parser.add_argument(
        "--trust-project", action="store_true", help="Authorize importing local project Python"
    )
    args = parser.parse_args()
    if args.hook:
        return stop()
    if not args.trust_project:
        parser.error(
            "manual verification requires --trust-project because Chirp imports and may call project code"
        )
    try:
        config = args.root.resolve() / CONFIG
        sys.stdout.write(verify(config) + "\n")
    except (VerificationError, OSError, ValueError, RuntimeError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
