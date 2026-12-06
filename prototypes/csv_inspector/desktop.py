"""Native export for the single-document inspector."""

from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def chosen_path(chosen: str | tuple[str, ...] | list[str] | None) -> Path | None:
    """Normalize a pywebview save result. Cocoa returns a string; other backends a sequence."""
    if not chosen:
        return None
    if isinstance(chosen, str):
        return Path(chosen)
    return Path(chosen[0])


def replace_file(destination: Path, contents: bytes) -> None:
    """Replace ``destination`` only after the temporary file is fully written."""
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(contents)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_document(window: Any, contents: bytes) -> bool:
    """Present the OS save dialog and replace the chosen file."""
    from webview import FileDialog

    chosen = window.create_file_dialog(
        FileDialog.SAVE,
        save_filename="corrected.csv",
        file_types=("CSV files (*.csv)",),
    )
    destination = chosen_path(chosen)
    if destination is None:
        return False
    replace_file(destination, contents)
    return True
