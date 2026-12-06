"""Export writes the selected file and leaves no temporary sibling behind."""

from __future__ import annotations

from pathlib import Path

from prototypes.csv_inspector.desktop import chosen_path, replace_file


def test_cancel_is_not_a_path() -> None:
    assert chosen_path(None) is None
    assert chosen_path("") is None
    assert chosen_path(()) is None


def test_cocoa_string_and_sequence_both_name_one_file(tmp_path: Path) -> None:
    path = tmp_path / "output.csv"
    assert chosen_path(str(path)) == path
    assert chosen_path((str(path),)) == path


def test_replace_file_is_atomic_and_cleans_the_temporary(tmp_path: Path) -> None:
    path = tmp_path / "output.csv"
    path.write_bytes(b"original")
    replace_file(path, b"Cocoa\r\n")
    assert path.read_bytes() == b"Cocoa\r\n"
    replace_file(path, b"Windows\r\n")
    assert path.read_bytes() == b"Windows\r\n"
    assert list(tmp_path.iterdir()) == [path]
