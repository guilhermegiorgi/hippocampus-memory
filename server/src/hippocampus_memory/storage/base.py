"""A base on disk: where the notes are and how they are read and written.

The files are always the source of truth. This module knows the folder layout,
walks it to list the notes, and writes files atomically so that a reader never
sees a half-written note.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..domain.layout import Layout
from ..domain.notes import Note, load_note

#: Suffix of every note file.
NOTE_SUFFIX = ".md"


@dataclass(frozen=True)
class FileEntry:
    """A Markdown file of the base, with the facts used to detect changes."""

    #: Path relative to the base root, in POSIX form.
    relative_path: str
    path: Path
    mtime_ns: int
    size: int


def entry_for(path: Path, root: Path) -> FileEntry:
    """Describe the file at ``path`` as an entry of the base rooted at ``root``."""
    stat = path.stat()
    return FileEntry(
        relative_path=path.resolve().relative_to(root.resolve()).as_posix(),
        path=path,
        mtime_ns=stat.st_mtime_ns,
        size=stat.st_size,
    )


class BrainBase:
    """The folder that holds a base."""

    def __init__(self, root: Path, layout: Layout | None = None) -> None:
        self.root = Path(root).resolve()
        self.layout = layout if layout is not None else Layout.load(self.root)

    # -- Well-known files at the root -------------------------------------

    @property
    def index_file(self) -> Path:
        """The entry point of the base (``index.md``)."""
        return self.root / "index.md"

    @property
    def handoff_file(self) -> Path:
        """The session handoff (``handoff.md``)."""
        return self.root / "handoff.md"

    @property
    def guide_file(self) -> Path:
        """The guide that tells agents how to work on the base (``AGENTS.md``)."""
        return self.root / "AGENTS.md"

    # -- Listing and reading ----------------------------------------------

    def list_files(self) -> list[FileEntry]:
        """Return every Markdown file of the base.

        Only the folders of the layout are walked, plus the fixed files at the
        root such as ``index.md``. Anything else in the folder, such as source
        code or a README, is not part of the base and is never returned. Hidden
        entries, including ``.git``, are skipped.
        """
        entries: list[FileEntry] = []
        for folder in self.layout.scan_folders:
            start = self.root / folder
            if not start.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(start):
                dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
                for name in sorted(filenames):
                    path = Path(dirpath) / name
                    if name.startswith(".") or path.suffix != NOTE_SUFFIX:
                        continue
                    entries.append(entry_for(path, self.root))
        for name in self.layout.fixed_files:
            path = self.root / name
            if path.is_file():
                entries.append(entry_for(path, self.root))
        return entries

    def resolve(self, relative_path: str) -> Path:
        """Return the absolute path of a file inside the base.

        Raises ``ValueError`` when the path would escape the base.
        """
        path = (self.root / relative_path).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"path escapes the base: {relative_path!r}")
        return path

    def entry(self, relative_path: str) -> FileEntry:
        """Return the entry of an existing file. Raises ``FileNotFoundError``."""
        return entry_for(self.resolve(relative_path), self.root)

    def load(self, target: FileEntry | str) -> Note:
        """Read and parse one note, given its entry or its relative path.

        Raises :class:`OSError` when the file cannot be read.
        """
        relative_path = target if isinstance(target, str) else target.relative_path
        return load_note(self.resolve(relative_path), relative_path)

    def load_all(self) -> list[Note]:
        """Read every note of the base, in path order."""
        return [self.load(entry) for entry in self.list_files()]

    def read_optional(self, relative_path: str) -> str | None:
        """Return the text of a file, or ``None`` when it does not exist."""
        path = self.resolve(relative_path)
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    # -- Writing -----------------------------------------------------------

    def write(self, relative_path: str, text: str) -> Path:
        """Write ``text`` to a file of the base, atomically.

        The text is written to a temporary file in the same folder and then
        moved over the target, so a concurrent reader sees either the old or the
        new content, never a partial one.
        """
        path = self.resolve(relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        )
        try:
            with handle:
                handle.write(text)
            os.replace(handle.name, path)
        except BaseException:
            Path(handle.name).unlink(missing_ok=True)
            raise
        return path

    def remove(self, relative_path: str) -> None:
        """Delete a file of the base. A missing file is not an error."""
        self.resolve(relative_path).unlink(missing_ok=True)
