"""Where each type of note lives.

The layout maps a note ``type`` to the folders that hold it. It is the single
place that knows the folder structure of a base. A base with custom entity
types only has to register them here with :meth:`Layout.register`.

The rule of the guide is one ``type`` per folder: a note's type decides where
its file is written, and the linter checks that a file found in a folder
declares the type that folder belongs to.

A base adds types of its own in a file called ``types.yml`` at its root, so
that it grows without a change in the code. :meth:`Layout.load` reads it.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .errors import StorageError
from .notes import Note

#: Name of the file at the root of a base that declares the types it adds.
TYPES_FILENAME = "types.yml"

#: Status values of a workstream. Each one is also the name of a subfolder.
WORKSTREAM_STATUSES = ("active", "completed", "someday")

#: Status values of a case.
CASE_STATUSES = ("open", "resolved")

#: Status values of a task. A task is ``open`` when anyone may take it,
#: ``doing`` while its assignee works on it, ``blocked`` while it waits for
#: something or someone, and ``done`` or ``dropped`` when it is finished.
TASK_STATUSES = ("open", "doing", "blocked", "done", "dropped")

#: Statuses of a task that is not finished yet.
UNFINISHED_STATUSES = ("open", "doing", "blocked")

#: Statuses that end a task, as ``completed`` ends a workstream.
FINISHED_STATUSES = ("done", "dropped")

_ID_RE = re.compile(r"^[a-z0-9]+(?:-+[a-z0-9]+)*$")
_MAX_ID_LENGTH = 120


def is_valid_id(note_id: str) -> bool:
    """Tell whether ``note_id`` can be a note id.

    An id is lowercase, uses digits and hyphens, starts and ends with a letter
    or a digit, and is at most 120 characters long. Runs of hyphens are allowed,
    so conversation ids such as ``ana--atlas--pricing--2026-01-31`` are valid.
    """
    return bool(note_id) and len(note_id) <= _MAX_ID_LENGTH and bool(_ID_RE.match(note_id))


@dataclass(frozen=True)
class TypeSpec:
    """What the layout knows about one note type."""

    #: The ``type`` declared in the frontmatter.
    type: str
    #: Folders, relative to the base root, where notes of this type may live.
    folders: tuple[str, ...]
    #: Frontmatter fields required in addition to ``id``, ``type``, ``aliases``
    #: and ``author``.
    required: tuple[str, ...] = ()
    #: When true, the note sits in a subfolder named after its ``status``.
    status_folders: bool = False
    #: The values ``status`` may take, when the type has a status.
    statuses: tuple[str, ...] = ()
    #: Frontmatter fields of this type that name other notes, and so must
    #: point to an existing note.
    references: tuple[str, ...] = ()
    #: When set, every note of this type has this exact file name.
    fixed_filename: str | None = None
    #: Size in bytes above which the linter warns that the note is growing
    #: beyond its reference size.
    max_bytes: int = 3072
    #: When true, the folder is created when the first note of this type is
    #: written, instead of when the base is created.
    on_demand: bool = False

    def allowed_folders(self) -> frozenset[str]:
        """Return every folder in which a note of this type may be placed."""
        if self.fixed_filename:
            return frozenset()
        if self.status_folders:
            return frozenset(
                posixpath.join(folder, status)
                for folder in self.folders
                for status in self.statuses
            )
        return frozenset(self.folders)

    def folder_for(self, frontmatter: Mapping[str, object]) -> str | None:
        """Return the folder for a note with the given frontmatter.

        Returns ``None`` when the type has status subfolders and the status is
        missing or not one of the allowed values.
        """
        if self.status_folders:
            status = str(frontmatter.get("status") or "").strip().lower()
            if status not in self.statuses:
                return None
            return posixpath.join(self.folders[0], status)
        return self.folders[0]

    @classmethod
    def from_mapping(cls, item: Mapping[str, Any]) -> TypeSpec:
        """Build a spec from the entry of a ``types.yml`` file.

        The names are those of the fields, with ``folder`` in place of
        ``folders``. Raises ``ValueError`` when the entry cannot be read.
        """
        if not isinstance(item, Mapping) or not str(item.get("type") or "").strip():
            raise ValueError("each type needs a name, as in: - type: client")
        folders = item.get("folders") or item.get("folder") or ()
        if isinstance(folders, str):
            folders = [folders]
        known = {
            "type",
            "folders",
            "folder",
            "required",
            "status_folders",
            "statuses",
            "references",
            "fixed_filename",
            "max_bytes",
            "on_demand",
        }
        unknown = sorted(str(key) for key in item if key not in known)
        if unknown:
            raise ValueError(f"unknown fields {', '.join(unknown)} in the type {item['type']!r}")
        return cls(
            type=str(item["type"]).strip(),
            folders=tuple(str(folder).strip().strip("/") for folder in folders),
            required=tuple(str(name) for name in item.get("required") or ()),
            status_folders=bool(item.get("status_folders", False)),
            statuses=tuple(str(status) for status in item.get("statuses") or ()),
            references=tuple(str(name) for name in item.get("references") or ()),
            fixed_filename=item.get("fixed_filename"),
            max_bytes=int(item.get("max_bytes", 3072)),
            on_demand=bool(item.get("on_demand", False)),
        )


def read_types_file(path: Path) -> list[TypeSpec]:
    """Return the types declared in the file at ``path``, or none when it is absent.

    Raises :class:`StorageError` when the file cannot be read or holds
    something that is not a list of types.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise StorageError(f"cannot read {path}: {exc.strerror}") from exc
    try:
        document = yaml.safe_load(text) or []
        if not isinstance(document, list):
            raise ValueError("the file must hold a list, with one entry per type")
        return [TypeSpec.from_mapping(item) for item in document]
    except (ValueError, TypeError, yaml.YAMLError) as exc:
        raise StorageError(f"the file {path} of custom types is not valid: {exc}") from exc


#: Reference size of the types that grow with their own dated history: a
#: workstream, a decision kept as a running record, a task, a case, the daily
#: and monthly logs, a conversation and the index. For them a note above the
#: usual size is the type working as the guide describes, not a defect, so the
#: size that is worth a warning sits far higher.
ACCUMULATING_BYTES = 32768

#: The default types of a base, as described in the guide.
DEFAULT_TYPE_SPECS: tuple[TypeSpec, ...] = (
    TypeSpec("person", ("entities/people",), max_bytes=2048),
    TypeSpec("org", ("entities/orgs",), max_bytes=2048),
    TypeSpec("project", ("entities/projects",), max_bytes=2048),
    TypeSpec("tool", ("entities/tools",), max_bytes=2048),
    TypeSpec("fact", ("knowledge/facts",), max_bytes=2048),
    TypeSpec("decision", ("knowledge/decisions",), max_bytes=ACCUMULATING_BYTES),
    TypeSpec("procedure", ("knowledge/procedures",)),
    TypeSpec("preference", ("knowledge/preferences",)),
    # Wide on purpose: a research note holds the synthesis, every source with its
    # address, the confidence and what stayed open. A study that outgrows this is
    # a document living outside the base, with the note as the distillation that
    # points to it.
    TypeSpec("research", ("knowledge/research",), max_bytes=16384, on_demand=True),
    TypeSpec(
        "workstream",
        ("workstreams",),
        required=("status",),
        status_folders=True,
        statuses=WORKSTREAM_STATUSES,
        max_bytes=ACCUMULATING_BYTES,
    ),
    TypeSpec(
        "case",
        ("workstreams/cases",),
        required=("status",),
        statuses=CASE_STATUSES,
        max_bytes=ACCUMULATING_BYTES,
        on_demand=True,
    ),
    TypeSpec(
        "task",
        ("workstreams/tasks",),
        required=("status",),
        statuses=TASK_STATUSES,
        references=("workstream",),
        max_bytes=ACCUMULATING_BYTES,
    ),
    TypeSpec("timeline-daily", ("timeline/daily",), max_bytes=ACCUMULATING_BYTES),
    TypeSpec(
        "timeline-monthly",
        ("timeline/monthly",),
        max_bytes=ACCUMULATING_BYTES,
        on_demand=True,
    ),
    TypeSpec("comms", ("comms/chat",), required=("channel", "date"), max_bytes=ACCUMULATING_BYTES),
    TypeSpec("index", (), fixed_filename="index.md", max_bytes=ACCUMULATING_BYTES),
)


class Layout:
    """The set of note types a base accepts and the folders they live in."""

    def __init__(self, specs: Iterable[TypeSpec] = ()) -> None:
        self._specs: dict[str, TypeSpec] = {}
        for spec in specs:
            self.register(spec)

    @classmethod
    def default(cls) -> Layout:
        """Return the layout described in the guide."""
        return cls(DEFAULT_TYPE_SPECS)

    @classmethod
    def load(cls, root: Path) -> Layout:
        """Return the layout of the base at ``root``.

        It is the layout of the guide, completed by the types the base declares
        in its ``types.yml``. A type declared there replaces a type of the same
        name, so a base can also move a type of the guide to another folder.
        """
        layout = cls.default()
        for spec in read_types_file(Path(root) / TYPES_FILENAME):
            layout.register(spec)
        return layout

    def register(self, spec: TypeSpec) -> None:
        """Add or replace a type. Used for custom entity types."""
        self._specs[spec.type] = spec

    def get(self, note_type: str) -> TypeSpec | None:
        """Return the spec of ``note_type``, or ``None`` if the type is unknown."""
        return self._specs.get(note_type)

    def __contains__(self, note_type: object) -> bool:
        return note_type in self._specs

    @property
    def types(self) -> tuple[str, ...]:
        """Every known type, in registration order."""
        return tuple(self._specs)

    @property
    def scan_folders(self) -> tuple[str, ...]:
        """The folders to walk to find every note of the base."""
        folders: dict[str, None] = {}
        for spec in self._specs.values():
            for folder in spec.folders:
                folders[folder] = None
        return tuple(folders)

    @property
    def starter_folders(self) -> tuple[str, ...]:
        """The folders to create when a base is created.

        Folders whose type appears on demand, such as ``timeline/monthly``, are
        left out.
        """
        return tuple(
            folder
            for spec in self._specs.values()
            if not spec.on_demand
            for folder in (sorted(spec.allowed_folders()) if spec.status_folders else spec.folders)
        )

    @property
    def fixed_files(self) -> tuple[str, ...]:
        """The files at the base root that are notes, such as ``index.md``."""
        return tuple(spec.fixed_filename for spec in self._specs.values() if spec.fixed_filename)

    def relative_path_for(
        self, note_id: str, note_type: str, frontmatter: Mapping[str, object]
    ) -> str:
        """Return the path, relative to the base root, where a note must be written.

        Raises ``KeyError`` for an unknown type and ``ValueError`` when the type
        has status subfolders and the status is not allowed.
        """
        spec = self._specs[note_type]
        if spec.fixed_filename:
            return spec.fixed_filename
        folder = spec.folder_for(frontmatter)
        if folder is None:
            allowed = ", ".join(spec.statuses)
            raise ValueError(f"status must be one of: {allowed}")
        return posixpath.join(folder, f"{note_id}.md")

    def placement_problem(self, note: Note) -> str | None:
        """Return why ``note`` is in the wrong place, or ``None`` if it is not.

        A note is out of place when its type is unknown, when it sits outside the
        folders of its type, or when a note with a fixed file name has another
        name.
        """
        spec = self._specs.get(note.type)
        if spec is None:
            return f"unknown type {note.type!r}"
        if spec.fixed_filename:
            if note.relative_path == spec.fixed_filename:
                return None
            return f"a note of type {note.type} must be named {spec.fixed_filename}"
        folder = posixpath.dirname(note.relative_path)
        if spec.status_folders:
            # A workstream sits exactly in the folder of its status, never above it.
            if folder in spec.allowed_folders():
                return None
        else:
            for allowed in spec.folders:
                if folder == allowed or folder.startswith(allowed.rstrip("/") + "/"):
                    return None
        expected = ", ".join(sorted(spec.allowed_folders()))
        return f"a note of type {note.type} belongs in {expected}"
