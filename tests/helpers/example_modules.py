"""Import-cache isolation for examples that share top-level helper names."""

import os
import sys
from collections.abc import Iterable
from pathlib import Path

_EXAMPLES_PREFIX = str(Path(__file__).resolve().parents[2] / "examples") + os.sep


def purge_example_modules(names: Iterable[str] | None = None) -> None:
    """Drop example imports, including namespace packages that lack a source file."""
    if names is None:
        names = tuple(sys.modules)
    for name in names:
        source = getattr(sys.modules.get(name), "__file__", None)
        if (
            name == "examples"
            or name.startswith("examples.")
            or (source and source.startswith(_EXAMPLES_PREFIX))
        ):
            sys.modules.pop(name, None)
