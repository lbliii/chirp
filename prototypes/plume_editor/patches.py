"""Byte-exact text patches with atomic multi-file writes and an undo history.

A change is a set of splices across one or more files. Each file carries the hash
it had when the change was planned. If a file changed underneath (an agent or a
text editor wrote it), applying refuses, and undo entries that touch that file are
dropped instead of being replayed over someone else's text.
"""

import hashlib
import itertools
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class StaleFileError(RuntimeError):
    """The file on disk is not the text the change was planned against."""


@dataclass(frozen=True, slots=True)
class Splice:
    file: str  # path relative to the workspace root
    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class Change:
    label: str
    splices: tuple[Splice, ...]
    before: dict[str, str]  # file -> hash before
    after: dict[str, str]  # file -> hash after
    inverse: tuple[Splice, ...]


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def apply_splices(text: str, splices: list[Splice]) -> tuple[str, list[Splice]]:
    """New text and the inverse splices (in new-text offsets). Splices must not overlap."""
    ordered = sorted(splices, key=lambda s: (s.start, s.end))
    for a, b in itertools.pairwise(ordered):
        if b.start < a.end:
            raise ValueError("overlapping edits")
    out: list[str] = []
    inverse: list[Splice] = []
    pos = 0
    shift = 0
    for s in ordered:
        if not 0 <= s.start <= s.end <= len(text):
            raise ValueError("edit outside the file")
        out.append(text[pos : s.start])
        out.append(s.text)
        new_start = s.start + shift
        inverse.append(Splice(s.file, new_start, new_start + len(s.text), text[s.start : s.end]))
        shift += len(s.text) - (s.end - s.start)
        pos = s.end
    out.append(text[pos:])
    return "".join(out), inverse


def write_atomic(files: dict[Path, str]) -> None:
    """Write every file through a temp file in its own folder, then replace them together."""
    temps: list[tuple[str, Path]] = []
    try:
        for path, text in files.items():
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".plume-edit-", suffix=".tmp")
            with os.fdopen(fd, "wb") as f:
                f.write(text.encode("utf-8"))
            if path.exists():
                os.chmod(tmp, path.stat().st_mode & 0o777)
            temps.append((tmp, path))
        for tmp, path in temps:
            os.replace(tmp, path)
    finally:
        for tmp, _ in temps:
            if os.path.exists(tmp):
                os.unlink(tmp)


@dataclass(slots=True)
class History:
    root: Path
    undo_stack: list[Change] = field(default_factory=list)
    redo_stack: list[Change] = field(default_factory=list)

    def path(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if not p.is_relative_to(self.root.resolve()):
            raise ValueError(f"{rel} is outside the workspace")
        return p

    def _commit(
        self, splices: list[Splice], expected: dict[str, str]
    ) -> tuple[dict[str, str], dict[str, str], list[Splice]]:
        by_file: dict[str, list[Splice]] = {}
        for s in splices:
            by_file.setdefault(s.file, []).append(s)
        before: dict[str, str] = {}
        after: dict[str, str] = {}
        inverse: list[Splice] = []
        writes: dict[Path, str] = {}
        for rel, group in by_file.items():
            text = read_text(self.path(rel))
            before[rel] = digest(text)
            if rel in expected and expected[rel] != before[rel]:
                raise StaleFileError(rel)
            new, inv = apply_splices(text, group)
            after[rel] = digest(new)
            inverse.extend(inv)
            writes[self.path(rel)] = new
        write_atomic(writes)
        return before, after, inverse

    def apply(self, label: str, splices: list[Splice], expected: dict[str, str]) -> Change:
        before, after, inverse = self._commit(splices, expected)
        change = Change(label, tuple(splices), before, after, tuple(inverse))
        self.undo_stack.append(change)
        self.redo_stack.clear()
        return change

    def drop_stale(self) -> int:
        """Forget history entries whose files no longer hold the text they left behind."""
        current: dict[str, str] = {}

        def now(rel: str) -> str:
            if rel not in current:
                p = self.path(rel)
                current[rel] = digest(read_text(p)) if p.exists() else ""
            return current[rel]

        dropped = 0
        while self.undo_stack and any(now(f) != h for f, h in self.undo_stack[-1].after.items()):
            self.undo_stack.clear()
            dropped += 1
        while self.redo_stack and any(now(f) != h for f, h in self.redo_stack[-1].before.items()):
            self.redo_stack.clear()
            dropped += 1
        return dropped

    def undo(self) -> Change | None:
        self.drop_stale()
        if not self.undo_stack:
            return None
        change = self.undo_stack.pop()
        self._commit(list(change.inverse), change.after)
        self.redo_stack.append(change)
        return change

    def redo(self) -> Change | None:
        self.drop_stale()
        if not self.redo_stack:
            return None
        change = self.redo_stack.pop()
        self._commit(list(change.splices), change.before)
        self.undo_stack.append(change)
        return change
