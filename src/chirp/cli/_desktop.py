"""``chirp desktop`` runs the sibling desktop distribution."""

from __future__ import annotations

from collections.abc import Callable

from chirp.packaging import IDENTITY


def install_message() -> str:
    """Tell the caller how to install the desktop distribution."""
    return (
        f"{IDENTITY.product} is not installed. "
        f"Install {IDENTITY.distribution} from the desktop/ distribution "
        f"in the Chirp repository, then run `{IDENTITY.command}` "
        f"or `chirp {IDENTITY.cli_group}` again."
    )


def load_desktop_main() -> Callable[..., None]:
    """Return ``chirp_desktop.cli.main``, or exit when the package is absent."""
    try:
        from chirp_desktop.cli import main
    except ImportError:
        raise SystemExit(install_message()) from None
    return main


def run_desktop(
    action: str,
    project: str,
    *,
    dry_run: bool = False,
    smoke: str | None = None,
    icon: str | None = None,
    output: str | None = None,
) -> None:
    """Delegate one ``chirp desktop`` subcommand to the desktop package."""
    main = load_desktop_main()
    argv = [action, "--project", project]
    if action == "build":
        if dry_run:
            argv.append("--dry-run")
        if smoke:
            argv.extend(["--smoke", smoke])
        if icon:
            argv.extend(["--icon", icon])
    elif action == "smoke" and output is not None:
        argv.extend(["--output", output])
    main(argv)


def desktop_run(project: str) -> None:
    run_desktop("run", project)


def desktop_build(
    project: str,
    *,
    dry_run: bool = False,
    smoke: str | None = None,
    icon: str | None = None,
) -> None:
    run_desktop("build", project, dry_run=dry_run, smoke=smoke, icon=icon)


def desktop_smoke(project: str, *, output: str | None = None) -> None:
    run_desktop("smoke", project, output=output)
