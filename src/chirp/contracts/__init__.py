"""Typed hypermedia contracts package."""

from typing import TYPE_CHECKING

from .declarations import FormContract, FragmentContract, RouteContract, SSEContract, contract
from .diff import ContractDiff, diff_contract_dicts
from .serialize import coverage_to_dict, issue_fingerprint, issue_to_dict, result_to_dict
from .types import CheckResult, ContractCoverage, ContractIssue, Owner, Severity

if TYPE_CHECKING:
    from chirp.webmcp import WebMCPForm

    from .checker import check_hypermedia_surface
    from .surface_diff import (
        check_at_git_ref,
        collect_check_json,
        collect_check_payload,
        collect_surface_diff,
        find_git_root,
        register_surface_diff_tool,
    )

_LAZY_IMPORTS = {
    "WebMCPForm": "chirp.webmcp",
    "check_at_git_ref": "chirp.contracts.surface_diff",
    "check_hypermedia_surface": "chirp.contracts.checker",
    "collect_check_json": "chirp.contracts.surface_diff",
    "collect_check_payload": "chirp.contracts.surface_diff",
    "collect_surface_diff": "chirp.contracts.surface_diff",
    "find_git_root": "chirp.contracts.surface_diff",
    "register_surface_diff_tool": "chirp.contracts.surface_diff",
}

__all__ = [
    "CheckResult",
    "ContractCoverage",
    "ContractDiff",
    "ContractIssue",
    "FormContract",
    "FragmentContract",
    "Owner",
    "RouteContract",
    "SSEContract",
    "Severity",
    "WebMCPForm",
    "check_at_git_ref",
    "check_hypermedia_surface",
    "collect_check_json",
    "collect_check_payload",
    "collect_surface_diff",
    "contract",
    "coverage_to_dict",
    "diff_contract_dicts",
    "find_git_root",
    "issue_fingerprint",
    "issue_to_dict",
    "register_surface_diff_tool",
    "result_to_dict",
]


def __getattr__(name: str) -> object:
    if module := _LAZY_IMPORTS.get(name):
        from importlib import import_module

        value = getattr(import_module(module), name)
        globals()[name] = value
        return value
    raise AttributeError(
        f"Module {__name__!r} has no attribute {name!r}. Use dir() to see its exports."
    )


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))
