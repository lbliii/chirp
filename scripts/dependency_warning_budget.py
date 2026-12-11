"""Expiring budget for dependency migration warnings (issue #918).

Every allowed warning records a source, rationale, owner, and expiry. The
default pytest lane (profile ``core``, including allowances written as
``dev``) fails when a dependency emits an unapproved migration warning or when
an allowance is expired. Optional compatibility allowances (``chirp-ui-compat``)
stay out of unrelated lanes, including the default summary, and are enforced
when that lane is selected.

Warnings raised from Chirp itself are not part of this budget and are not
filtered. ``CHIRP_DEPENDENCY_WARNING_BUDGET`` points the checker at a fixture
file; CI uses the committed budget.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUDGET = Path(__file__).resolve().with_name("dependency_warning_budget.toml")
BUDGET_ENV = "CHIRP_DEPENDENCY_WARNING_BUDGET"
CAPABILITY_LANE_ENV = "CHIRP_CAPABILITY_LANE"
CORE_PROFILE = "core"
SCHEMA_VERSION = 1
MIGRATION_CATEGORIES = frozenset(
    {
        "DeprecationWarning",
        "PendingDeprecationWarning",
        "FutureWarning",
        # Kida's Jinja-compatibility signal. It subclasses UserWarning, not
        # DeprecationWarning, but it is a dependency migration warning.
        "MigrationWarning",
    }
)
# Compatibility-only allowances are omitted outside their own lane so they do
# not fail or clutter unrelated output. Other profiles do not get that pass.
COMPAT_PROFILES = frozenset({"chirp-ui-compat"})
ACTIVE_LANE_ALIASES = {"chirp-ui-compat-shells": "chirp-ui-compat"}
# CI overlays that are not supported install profiles (decision #908). An
# allowance may name one so its warnings stay on that lane.
ISOLATED_LANES = frozenset({"query-interop"})
_ALLOWANCE_FIELDS = frozenset(
    {"source", "rationale", "owner", "expiry", "category", "message", "profile", "module"}
)
_REQUIRED_FIELDS = ("source", "rationale", "owner", "expiry", "category", "message", "profile")


@dataclass(frozen=True, slots=True)
class Allowance:
    """One time-bounded permission for a dependency migration warning."""

    source: str
    rationale: str
    owner: str
    expiry: date
    category: str
    message: str
    profile: str
    module: str
    message_re: re.Pattern[str]
    module_re: re.Pattern[str] | None


@dataclass(frozen=True, slots=True)
class ObservedWarning:
    """A migration warning the budget can accept, hide, or reject."""

    category: str
    message: str
    filename: str
    lineno: int = 0
    category_names: tuple[str, ...] = ()
    category_module: str = "builtins"
    nodeid: str = ""

    def names(self) -> tuple[str, ...]:
        return self.category_names or (self.category,)


@dataclass(frozen=True, slots=True)
class BudgetResult:
    """Checker outcome. ``hidden`` warnings are owned by another lane."""

    errors: tuple[str, ...] = ()
    hidden: tuple[tuple[str, str], ...] = ()


def budget_path() -> Path:
    """Return the fixture override or the committed budget file."""
    override = os.environ.get(BUDGET_ENV, "").strip()
    if override:
        return Path(override)
    return DEFAULT_BUDGET


def canonical_profile(profile: str) -> str:
    """Map the default contributor lane onto ``core``.

    ``dev`` is the dependency profile used by the ordinary test run. Allowances
    for that run may say ``core`` or ``dev``; both are the default lane.
    """
    if profile in {CORE_PROFILE, "dev"}:
        return CORE_PROFILE
    return profile


def resolve_active_profile(lane: str | None) -> str:
    """Return the budget profile for a pytest capability lane, or ``core``."""
    raw = (lane or "").strip()
    if raw in {"", CORE_PROFILE, "dev"}:
        return CORE_PROFILE
    return ACTIVE_LANE_ALIASES.get(raw, raw)


def supported_profile_ids() -> frozenset[str]:
    """Profile ids from the #908 matrix. Import works as a script or a module."""
    try:
        from dependency_profiles import SUPPORTED_PROFILES
    except ImportError:
        from scripts.dependency_profiles import SUPPORTED_PROFILES
    return frozenset(profile.id for profile in SUPPORTED_PROFILES)


def is_framework_filename(filename: str) -> bool:
    """True when the warning is attributed to Chirp, not a dependency."""
    parts = Path(filename).parts
    for index, part in enumerate(parts[:-1]):
        if parts[index + 1] == "chirp" and part in {"src", "site-packages"}:
            return True
    return False


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def is_external_filename(filename: str, *, repo_root: Path) -> bool:
    """True when the warning file lives in an environment or outside the repo."""
    path = Path(filename)
    if not path.is_absolute():
        return False
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    repo = repo_root.resolve()
    if _is_relative_to(resolved, repo / ".venv"):
        return True
    prefix = Path(sys.prefix).resolve()
    if _is_relative_to(resolved, prefix):
        return True
    return not _is_relative_to(resolved, repo)


def is_dependency_warning(warning: ObservedWarning, *, repo_root: Path) -> bool:
    """Return whether this migration warning belongs to the dependency budget.

    Chirp's own warnings stay on pytest's normal path: they are neither failed
    nor hidden by the budget. A third-party warning class still counts when
    stacklevel points the filename at a test or application frame.
    """
    if not any(name in MIGRATION_CATEGORIES for name in warning.names()):
        return False
    if is_framework_filename(warning.filename):
        return False
    module = warning.category_module
    if module == "chirp" or module.startswith("chirp."):
        return False
    if module not in {"builtins", "__main__", ""}:
        return True
    return is_external_filename(warning.filename, repo_root=repo_root)


def observed_from_warning(message: Any, *, nodeid: str = "") -> ObservedWarning:
    """Build an observation from ``warnings.WarningMessage``."""
    category = message.category
    names = tuple(
        cls.__name__
        for cls in category.__mro__
        if isinstance(cls, type) and issubclass(cls, Warning)
    )
    return ObservedWarning(
        category=category.__name__,
        message=str(message.message),
        filename=message.filename,
        lineno=int(message.lineno or 0),
        category_names=names,
        category_module=getattr(category, "__module__", "") or "",
        nodeid=nodeid,
    )


def _unique(items: Sequence[str]) -> tuple[str, ...]:
    seen: list[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return tuple(seen)


def _parse_expiry(value: object, *, label: str) -> tuple[date | None, str | None]:
    if isinstance(value, datetime):
        return None, f"{label}: expiry must be a date, not a datetime"
    if isinstance(value, date):
        return value, None
    if isinstance(value, str):
        try:
            return date.fromisoformat(value), None
        except ValueError:
            return None, f"{label}: expiry {value!r} is not an ISO date"
    return None, f"{label}: expiry must be an ISO date"


def parse_budget(
    text: str, *, origin: str = "<budget>"
) -> tuple[tuple[Allowance, ...], tuple[str, ...]]:
    """Parse a budget document. Invalid rows are errors, not silent skips."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return (), (f"{origin}: invalid TOML: {exc}",)
    if not isinstance(data, dict):
        return (), (f"{origin}: budget must be a TOML table",)
    if data.get("schema_version") != SCHEMA_VERSION:
        return (), (f"{origin}: expected schema_version {SCHEMA_VERSION}",)
    rows = data.get("allowance", [])
    if not isinstance(rows, list):
        return (), (f"{origin}: allowance must be an array of tables",)

    profiles = supported_profile_ids()
    allowances: list[Allowance] = []
    errors: list[str] = []
    seen: set[tuple[str, str, str, str]] = set()
    for index, row in enumerate(rows, start=1):
        label = f"{origin}: allowance {index}"
        if not isinstance(row, dict):
            errors.append(f"{label}: expected a table")
            continue
        unknown = sorted(set(row) - _ALLOWANCE_FIELDS)
        if unknown:
            errors.append(f"{label}: unknown field(s): {', '.join(unknown)}")
        missing = [field for field in _REQUIRED_FIELDS if field not in row]
        for field in _REQUIRED_FIELDS:
            if field == "expiry" or field in missing:
                continue
            if not str(row.get(field, "")).strip():
                missing.append(field)
        if missing:
            errors.append(f"{label}: missing {', '.join(missing)}")
            continue
        expiry, expiry_error = _parse_expiry(row.get("expiry"), label=label)
        if expiry_error or expiry is None:
            errors.append(expiry_error or f"{label}: missing expiry")
            continue
        source = str(row["source"]).strip()
        rationale = str(row["rationale"]).strip()
        owner = str(row["owner"]).strip()
        category = str(row["category"]).strip()
        message = str(row["message"]).strip()
        profile = canonical_profile(str(row["profile"]).strip())
        module = str(row.get("module", "")).strip()
        label = f"{origin}: allowance {index} ({source})"
        if not all((source, rationale, owner, category, message)):
            errors.append(
                f"{label}: source, rationale, owner, category, and message must be non-empty"
            )
            continue
        if category not in MIGRATION_CATEGORIES:
            errors.append(
                f"{label}: category {category!r} is not a migration warning "
                f"({', '.join(sorted(MIGRATION_CATEGORIES))})"
            )
            continue
        if profile != CORE_PROFILE and profile not in profiles and profile not in ISOLATED_LANES:
            errors.append(
                f"{label}: profile {profile!r} is not {CORE_PROFILE!r}, "
                "a supported dependency profile, or an isolated lane"
            )
            continue
        try:
            message_re = re.compile(message)
        except re.error as exc:
            errors.append(f"{label}: message is not a valid regular expression: {exc}")
            continue
        module_re: re.Pattern[str] | None = None
        if module:
            try:
                module_re = re.compile(module)
            except re.error as exc:
                errors.append(f"{label}: module is not a valid regular expression: {exc}")
                continue
        key = (profile, category, message, module)
        if key in seen:
            errors.append(f"{label}: duplicate allowance for profile {profile} message {message!r}")
            continue
        seen.add(key)
        allowances.append(
            Allowance(
                source=source,
                rationale=rationale,
                owner=owner,
                expiry=expiry,
                category=category,
                message=message,
                profile=profile,
                module=module,
                message_re=message_re,
                module_re=module_re,
            )
        )
    return tuple(allowances), tuple(errors)


def load_budget(path: Path) -> tuple[tuple[Allowance, ...], tuple[str, ...]]:
    """Read a budget file. A missing file is an error, not an empty allowlist."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        return (), (f"{path}: could not read dependency-warning budget: {reason}",)
    return parse_budget(text, origin=str(path))


def _matches(allowance: Allowance, warning: ObservedWarning) -> bool:
    if allowance.category not in warning.names():
        return False
    if allowance.message_re.search(warning.message) is None:
        return False
    return allowance.module_re is None or allowance.module_re.search(warning.filename) is not None


def _usable(allowance: Allowance, today: date) -> bool:
    """An allowance is valid on dates strictly before its expiry date."""
    return allowance.expiry > today


def _authorizes(allowance: Allowance, profile: str, today: date) -> bool:
    if not _usable(allowance, today):
        return False
    if allowance.profile == CORE_PROFILE:
        return True
    return allowance.profile == profile


def _suppresses(allowance: Allowance, profile: str, today: date) -> bool:
    """Hide a still-valid compatibility warning outside the lane that owns it."""
    if not _usable(allowance, today):
        return False
    if allowance.profile not in COMPAT_PROFILES:
        return False
    return profile != allowance.profile


def evaluate(
    allowances: Sequence[Allowance],
    observations: Sequence[ObservedWarning],
    *,
    profile: str,
    today: date,
    structural_errors: Sequence[str] = (),
) -> BudgetResult:
    """Validate allowances and compare them with observed dependency warnings."""
    errors = [
        *structural_errors,
        *(
            "expired dependency-warning allowance: "
            f"source={allowance.source!r} profile={allowance.profile} "
            f"owner={allowance.owner} expiry={allowance.expiry.isoformat()} "
            f"(today {today.isoformat()}). Renew the expiry or remove the allowance."
            for allowance in allowances
            if allowance.expiry <= today
        ),
    ]
    hidden: list[tuple[str, str]] = []
    for warning in observations:
        matches = [allowance for allowance in allowances if _matches(allowance, warning)]
        if any(_authorizes(allowance, profile, today) for allowance in matches):
            continue
        if any(_suppresses(allowance, profile, today) for allowance in matches):
            hidden.append((warning.message, warning.filename))
            continue
        where = f" during {warning.nodeid}" if warning.nodeid else ""
        errors.append(
            f"unapproved dependency warning ({warning.category}) on profile {profile}: "
            f"{warning.message} ({warning.filename}:{warning.lineno}){where}. "
            "Add an allowance with source, rationale, owner, and expiry, or remove the warning."
        )
    return BudgetResult(errors=_unique(errors), hidden=tuple(dict.fromkeys(hidden)))


def load_observed(path: Path) -> tuple[tuple[ObservedWarning, ...], tuple[str, ...]]:
    """Load observations from a JSON list. Used by the checker CLI."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return (), (f"{path}: could not read observations: {exc}",)
    if not isinstance(payload, list):
        return (), (f"{path}: observations must be a JSON list",)
    observations: list[ObservedWarning] = []
    errors: list[str] = []
    for index, row in enumerate(payload, start=1):
        if not isinstance(row, Mapping):
            errors.append(f"{path}: observation {index} must be an object")
            continue
        try:
            names = tuple(row.get("category_names") or ())
            observations.append(
                ObservedWarning(
                    category=str(row["category"]),
                    message=str(row["message"]),
                    filename=str(row["filename"]),
                    lineno=int(row.get("lineno") or 0),
                    category_names=names,
                    category_module=str(row.get("category_module") or "builtins"),
                    nodeid=str(row.get("nodeid") or ""),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"{path}: observation {index} is invalid: {exc}")
    return tuple(observations), tuple(errors)


def main(argv: list[str] | None = None) -> int:
    """Validate the budget and any explicitly supplied observations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=Path, default=None)
    parser.add_argument("--today", default=None, help="ISO date; default is today")
    parser.add_argument(
        "--profile", default=None, help="Budget profile; default follows the lane env"
    )
    parser.add_argument(
        "--observed", type=Path, default=None, help="JSON list of warnings to check"
    )
    args = parser.parse_args(argv)

    path = args.budget if args.budget is not None else budget_path()
    try:
        today = date.fromisoformat(args.today) if args.today else date.today()
    except ValueError:
        print(f"--today {args.today!r} is not an ISO date", file=sys.stderr)
        return 2
    if args.profile is None:
        profile = resolve_active_profile(os.environ.get(CAPABILITY_LANE_ENV))
    else:
        profile = resolve_active_profile(args.profile)

    allowances, structural = load_budget(path)
    observations: tuple[ObservedWarning, ...] = ()
    if args.observed is not None:
        observations, observed_errors = load_observed(args.observed)
        structural = (*structural, *observed_errors)
    result = evaluate(
        allowances,
        observations,
        profile=profile,
        today=today,
        structural_errors=structural,
    )
    if result.errors:
        print("\n".join(result.errors), file=sys.stderr)
        return 1
    print(
        f"Dependency warning budget passed ({path}, profile {profile}, "
        f"{len(allowances)} allowance(s))."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
