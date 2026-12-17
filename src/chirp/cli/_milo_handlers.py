"""Typed Milo adapters for Chirp-owned CLI handlers.

This module is imported only after Milo selects a command. The functions keep
the public typed contract separate from the existing handler modules while the
handlers continue to own domain behavior and terminal output.
"""

from __future__ import annotations

import traceback
from types import SimpleNamespace
from typing import Annotated, Any

from milo import MinLen, Option, Positional


def _args(**values: object) -> Any:
    return SimpleNamespace(**values)


def new_command(
    name: Annotated[str, Positional("name")],
    minimal: bool = False,
    stream: bool = False,
    sse: bool = False,
    shell: bool = False,
    ai: bool = False,
    skill: bool = False,
    desktop: bool = False,
) -> None:
    """Create a new project.

    Args:
        name: Project directory name.
        minimal: Generate a minimal single-file project.
        stream: Include the simulated token-streaming demo.
        sse: Include SSE boilerplate.
        shell: Generate a project with a persistent app shell.
        ai: Scaffold AI chat and its secure supporting stack.
        skill: Scaffold a signed skill app (skill.tool + secure stack).
        desktop: Generate a desktop project that opens with chirp desktop run.
    """
    from chirp.cli._new import create_project

    create_project(
        _args(
            name=name,
            minimal=minimal,
            stream=stream,
            sse=sse,
            shell=shell,
            ai=ai,
            skill=skill,
            desktop=desktop,
        )
    )


def _server_command(
    command: str,
    app: str,
    host: str | None,
    port: int | None,
    production: bool,
    workers: int | None,
    metrics: bool,
    rate_limit: bool,
    queue: bool,
    sentry_dsn: str | None,
) -> None:
    from chirp.cli import _PassthroughError
    from chirp.cli._run import run_server

    try:
        run_server(
            _args(
                command=command,
                app=app,
                host=host,
                port=port,
                production=production,
                workers=workers,
                metrics=metrics,
                rate_limit=rate_limit,
                queue=queue,
                sentry_dsn=sentry_dsn,
                dev_browser_reload=command == "dev",
            )
        )
    except Exception as exc:
        raise _PassthroughError(exc) from exc


def run_command(
    app: Annotated[str, Positional("app")],
    host: str | None = None,
    port: int | None = None,
    production: bool = False,
    workers: int | None = None,
    metrics: bool = False,
    rate_limit: bool = False,
    queue: bool = False,
    sentry_dsn: str | None = None,
) -> None:
    """Start a Chirp server.

    Args:
        app: Application import string, for example myapp:app.
        host: Bind host address.
        port: Bind port number.
        production: Run in production mode.
        workers: Worker count; zero selects automatically.
        metrics: Enable the Prometheus metrics endpoint.
        rate_limit: Enable per-IP rate limiting.
        queue: Enable request queueing.
        sentry_dsn: Sentry DSN for error tracking.
    """
    _server_command(
        "run", app, host, port, production, workers, metrics, rate_limit, queue, sentry_dsn
    )


def dev_command(
    app: Annotated[str, Positional("app")],
    host: str | None = None,
    port: int | None = None,
    production: bool = False,
    workers: int | None = None,
    metrics: bool = False,
    rate_limit: bool = False,
    queue: bool = False,
    sentry_dsn: str | None = None,
) -> None:
    """Start a Chirp development server with browser reload.

    Args:
        app: Application import string, for example myapp:app.
        host: Bind host address.
        port: Bind port number.
        production: Run in production mode.
        workers: Worker count; zero selects automatically.
        metrics: Enable the Prometheus metrics endpoint.
        rate_limit: Enable per-IP rate limiting.
        queue: Enable request queueing.
        sentry_dsn: Sentry DSN for error tracking.
    """
    _server_command(
        "dev", app, host, port, production, workers, metrics, rate_limit, queue, sentry_dsn
    )


def check_command(
    app: Annotated[str, Positional("app")],
    warnings_as_errors: bool = False,
    coverage: bool = False,
    deploy: bool = False,
    json: bool = False,
    baseline: Annotated[str | None, Option(metavar="PATH")] = None,
    include_info: bool = False,
    all_owners: bool = False,
    profile: Annotated[str | None, Option(metavar="NAME")] = None,
) -> dict[str, Any]:
    """Validate an application's hypermedia contracts.

    Args:
        app: Application import string, for example myapp:app.
        warnings_as_errors: Fail when contract warnings are present.
        coverage: Show route and template coverage counters.
        deploy: Use production-posture severity and strict warnings.
        json: Emit the stable JSON contract report.
        baseline: Compare with a prior JSON baseline at this path.
        include_info: Include informational findings in structured output.
        all_owners: Also report warnings and infos owned by frameworks, libraries, or Chirp.
        profile: Optional check profile. ``desktop`` flags external script URLs.
    """
    from chirp.cli._check import collect_check_result

    return collect_check_result(
        app,
        warnings_as_errors=warnings_as_errors,
        coverage=coverage,
        deploy=deploy,
        json_output=json,
        baseline=baseline,
        include_info=include_info,
        profile=profile,
        all_owners=all_owners,
    )


def diff_command(
    app: Annotated[str, Positional("app")],
    base: Annotated[str, Option(metavar="REF")],
    json: bool = False,
    warnings_as_errors: bool = False,
    deploy: bool = False,
    include_info: bool = False,
) -> dict[str, Any]:
    """Diff an application's hypermedia contracts.

    Args:
        app: Application import string, for example myapp:app.
        base: Git ref to compare against.
        json: Emit a stable JSON diff payload.
        warnings_as_errors: Fail when new warnings appear.
        deploy: Use production-posture severity and strict warnings.
        include_info: Include informational findings in the diff.
    """
    from chirp.cli._diff import collect_diff_result

    return collect_diff_result(
        app,
        base,
        json_output=json,
        warnings_as_errors=warnings_as_errors,
        deploy=deploy,
        include_info=include_info,
    )


def inspect_command(
    app: Annotated[str, Positional("app")],
    agent_context: bool = False,
    json: bool = False,
) -> dict[str, Any]:
    """Report versions, the Kida dialect, and the app component catalog.

    Args:
        app: Application import string, for example myapp:app.
        agent_context: Select the chirp.agent-context/1 profile.
        json: Emit the stable JSON agent-context document.
    """
    # The flag names the only profile. Omitting it still emits that document.
    _ = agent_context
    from chirp.cli._agent_context import collect_agent_context

    return collect_agent_context(app, json_output=json)


def routes_command(app: Annotated[str, Positional("app")]) -> dict[str, Any]:
    """List registered routes.

    Args:
        app: Application import string, for example myapp:app.
    """
    from chirp.cli._routes import collect_routes_result

    return collect_routes_result(app)


def security_check_command(app: Annotated[str, Positional("app")]) -> None:
    """Audit an application's security configuration.

    Args:
        app: Application import string, for example myapp:app.
    """
    from chirp.cli._security_check import run_security_check

    try:
        run_security_check(_args(app=app))
    except ModuleNotFoundError, AttributeError, TypeError:
        traceback.print_exc()
        raise SystemExit(1) from None


def freeze_command(
    app: Annotated[str, Positional("app")],
    output: Annotated[str, Positional("output")],
    exclude: Annotated[list[str] | None, Option(metavar="EXCLUDE"), MinLen(1)] = None,
) -> None:
    """Render routes to static HTML files.

    Args:
        app: Application import string, for example myapp:app.
        output: Output directory for frozen HTML files.
        exclude: One or more URL prefixes to exclude.
    """
    from chirp.cli._freeze import run_freeze

    run_freeze(_args(app=app, output=output, exclude=exclude))


def makemigrations_command(
    db: Annotated[str, Option(metavar="DB")],
    schema: Annotated[str, Option(metavar="SCHEMA")],
    migrations_dir: Annotated[str, Option(metavar="MIGRATIONS_DIR")] = "migrations",
) -> None:
    """Generate a schema migration from a SQL diff.

    Args:
        db: Database URL.
        schema: SQL schema file or Python module containing SCHEMA.
        migrations_dir: Output directory for migration files.
    """
    from chirp.cli._makemigrations import run_makemigrations

    run_makemigrations(_args(db=db, schema=schema, migrations_dir=migrations_dir))


def migrate_command(
    db: Annotated[str, Option(metavar="DB")],
    migrations_dir: Annotated[str, Option(metavar="MIGRATIONS_DIR")] = "migrations",
) -> None:
    """Apply pending schema migrations.

    Args:
        db: Database URL.
        migrations_dir: Directory containing migration files.
    """
    from chirp.cli._migrate import run_migrate

    run_migrate(_args(db=db, migrations_dir=migrations_dir))


def shapes_codegen_command(
    path: Annotated[str, Positional("path")] = ".",
    dry_run: bool = False,
    audit: bool = False,
    migrations: Annotated[str, Option(metavar="MIGRATIONS_DIR")] = "migrations",
) -> None:
    """Suggest @shape decorators and audit Shape drift.

    Args:
        path: File or directory to scan; with --audit, an app import string.
        dry_run: Print suggestions without writing files.
        audit: Audit surface contracts for missing Shapes.
        migrations: Reserved migration directory for future incremental output.
    """
    from chirp.cli._shapes_codegen import run_shapes_codegen

    run_shapes_codegen(_args(path=path, dry_run=dry_run, audit=audit, migrations_dir=migrations))


def desktop_run_command(
    project: Annotated[str, Option(metavar="PATH")] = ".",
) -> None:
    """Open the configured Chirp app in a local window.

    Args:
        project: Project directory containing pyproject.toml.
    """
    from chirp.cli._desktop import desktop_run

    desktop_run(project)


def desktop_build_command(
    project: Annotated[str, Option(metavar="PATH")] = ".",
    dry_run: bool = False,
    smoke: Annotated[str | None, Option(metavar="FILE")] = None,
    icon: Annotated[str | None, Option(metavar="PATH")] = None,
) -> None:
    """Bundle the configured Chirp app as a macOS .app.

    Args:
        project: Project directory containing pyproject.toml.
        dry_run: Print the macOS bundle plan without running PyInstaller.
        smoke: Embed a module that defines verify(window).
        icon: 1024x1024 PNG or .icns. Overrides icon in pyproject.toml.
    """
    from chirp.cli._desktop import desktop_build

    desktop_build(project, dry_run=dry_run, smoke=smoke, icon=icon)


def desktop_smoke_command(
    project: Annotated[str, Option(metavar="PATH")] = ".",
    output: Annotated[str | None, Option(metavar="PATH")] = None,
) -> None:
    """Build a macOS arm64 .app and run the windowless frozen smoke.

    Args:
        project: Project directory containing pyproject.toml.
        output: Where to write the chirp.desktop-smoke/1 report.
    """
    from chirp.cli._desktop import desktop_smoke

    desktop_smoke(project, output=output)


def skill_publish_command(
    app: Annotated[str, Positional("app")],
    corpus: Annotated[str | None, Option(metavar="PATH")] = None,
    fixture: bool = False,
    warnings_as_errors: bool = False,
    json: bool = False,
) -> dict[str, Any]:
    """Run the skill publish gate (check + freeze + smoke) and emit a receipt.

    Args:
        app: Application import string, for example myapp:app.
        corpus: JSON path to a golden NL smoke corpus (array of CorpusPrompt).
        fixture: Use the built-in fixture-echo corpus from chirp.skill.smoke.
        warnings_as_errors: Fail the check stage when contract warnings exist.
        json: Emit the stable JSON publish receipt.
    """
    from chirp.cli._skill_publish import collect_skill_publish_result

    return collect_skill_publish_result(
        app,
        corpus=corpus,
        fixture=fixture,
        warnings_as_errors=warnings_as_errors,
        json_output=json,
    )
