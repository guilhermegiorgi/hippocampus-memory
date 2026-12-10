"""Notes: frontmatter, title, aliases and the canonical file format.

A note is a Markdown file with three parts:

- an optional YAML frontmatter block between two ``---`` lines;
- a title, which is the first level-one heading;
- a body, which is everything else.

The note ``id`` is the file name without ``.md``; it is the key other notes
link to and it never changes.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .links import extract_links

_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.MULTILINE)
_FRONTMATTER_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?$")

#: Frontmatter fields written first, in this order, by :func:`render_note`.
LEADING_FIELDS = ("id", "type", "status", "aliases", "author")


def is_valid_key(key: str) -> bool:
    """Tell whether ``key`` can be used as a frontmatter field name."""
    return bool(_FRONTMATTER_KEY_RE.match(key))


def split_frontmatter(text: str) -> tuple[dict[str, Any], str, list[str]]:
    """Split a note file into its frontmatter and its body.

    Returns the frontmatter mapping (empty when absent), the Markdown body and
    the list of format problems found. Parsing never raises: the linter needs to
    report a malformed note rather than crash on it.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text, ["missing frontmatter"]
    end = next((i for i in range(1, len(lines)) if lines[i].strip() in ("---", "...")), None)
    if end is None:
        return {}, "".join(lines[1:]), ["unterminated frontmatter"]
    raw_frontmatter = "".join(lines[1:end])
    body = "".join(lines[end + 1 :])
    try:
        data = yaml.safe_load(raw_frontmatter)
    except yaml.YAMLError:
        return {}, body, ["frontmatter is not valid YAML"]
    if data is None:
        return {}, body, []
    if not isinstance(data, dict):
        return {}, body, ["frontmatter is not a mapping"]
    return {str(key): _as_text(value) for key, value in data.items()}, body, []


def _as_text(value: Any) -> Any:
    """Keep dates as text.

    YAML reads an unquoted ``2026-01-31`` as a date. Notes use dates as text,
    in the ``YYYY-MM-DD`` form, so the text form is restored.
    """
    if isinstance(value, dt.date):
        return value.isoformat()
    return value


def title_of(body: str) -> str | None:
    """Return the first level-one heading of ``body``, without it, ``None``."""
    match = _H1_RE.search(body)
    return match.group(1).strip() if match else None


@dataclass(frozen=True)
class Note:
    """A note read from disk.

    ``id`` is always the file name, because that is what links point to. The
    values in ``frontmatter`` are kept as parsed, and :attr:`problems` lists the
    format problems found while reading, so that a malformed note can still be
    inspected.
    """

    id: str
    #: Path of the file relative to the base root, in POSIX form.
    relative_path: str
    path: Path
    frontmatter: dict[str, Any]
    #: Markdown content without the frontmatter block.
    body: str
    raw: str
    problems: tuple[str, ...] = ()

    @property
    def type(self) -> str:
        """The note type declared in the frontmatter, or ``""``."""
        value = self.frontmatter.get("type")
        return str(value) if value is not None else ""

    @property
    def title(self) -> str:
        """The first level-one heading, falling back to the id."""
        return title_of(self.body) or self.id

    @property
    def aliases(self) -> list[str]:
        """The alternative names of the note, as a list of strings."""
        value = self.frontmatter.get("aliases")
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value if item is not None]
        return []

    @property
    def author(self) -> str:
        """The id of the agent that created the note."""
        return str(self.frontmatter.get("author") or "")

    @property
    def status(self) -> str:
        """The status declared in the frontmatter, or ``""``."""
        return str(self.frontmatter.get("status") or "")

    @property
    def persona(self) -> str:
        """The persona the agent declared it was acting under, or ``""``.

        The persona is declared by the agent itself and is not checked: the
        token remains the identity. It says under which function the agent
        acted, so that one token may serve several personas.
        """
        return str(self.frontmatter.get("persona") or "").strip()

    @property
    def size_bytes(self) -> int:
        """Size of the file on disk, in bytes."""
        return len(self.raw.encode("utf-8"))

    def links(self) -> list[str]:
        """Return the ids this note links to."""
        return extract_links(self.body)

    @property
    def version(self) -> str:
        """A digest of the file as it is now.

        It changes with every write, so an agent that read the note can say
        which version it is replacing, and a write made meanwhile by another
        agent is caught instead of erased.
        """
        return hashlib.sha256(self.raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        """Return the note as the JSON payload shared by both adapters."""
        return {
            "id": self.id,
            "type": self.type,
            "path": self.relative_path,
            "title": self.title,
            "aliases": self.aliases,
            "author": self.author,
            "version": self.version,
            "frontmatter": self.frontmatter,
            "body": self.body,
            "links": self.links(),
            "problems": list(self.problems),
        }


def load_note(path: Path, relative_path: str) -> Note:
    """Read the note at ``path`` and parse it. Raises :class:`OSError` if unreadable."""
    raw = path.read_text(encoding="utf-8")
    frontmatter, body, problems = split_frontmatter(raw)
    note_id = Path(relative_path).stem
    declared = frontmatter.get("id")
    if declared is not None and str(declared) != note_id:
        problems.append(f"frontmatter id {declared!r} differs from the file name")
    return Note(
        id=note_id,
        relative_path=relative_path,
        path=path,
        frontmatter=frontmatter,
        body=body,
        raw=raw,
        problems=tuple(problems),
    )


def dump_value(value: Any) -> str:
    """Render a frontmatter value on one line, quoting it only when YAML requires.

    A list is written in flow style, as ``[a, b]``. The document-end marker
    that PyYAML appends to a bare scalar is removed, since the value becomes
    one line of a larger document.
    """
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(dump_value(item) for item in value) + "]"
    dumped = yaml.safe_dump(
        value, default_flow_style=True, allow_unicode=True, width=1_000_000
    ).strip()
    if dumped.endswith("\n..."):
        dumped = dumped[:-4].rstrip()
    if isinstance(value, str) and _DATE_RE.match(value):
        dumped = value
    return dumped


def body_without_title(body: str) -> str:
    """Return ``body`` without its first level-one heading line."""
    return _H1_RE.sub("", body, count=1)


def render_note(note_id: str, note_type: str, fields: dict[str, Any], body: str) -> str:
    """Return the full text of a note in the canonical format.

    ``fields`` holds the extra frontmatter values, such as ``status`` or
    ``verified``. The ``id`` and the ``type`` always come from the arguments,
    and the leading fields are written in a fixed order so that files written by
    different agents look the same.
    """
    merged: dict[str, Any] = {
        "id": note_id,
        "type": note_type,
        "aliases": [],
        "author": "",
    }
    for key, value in fields.items():
        # A field set to None is left out, which is how a replacement removes it.
        if key not in ("id", "type") and value is not None:
            merged[key] = value
    ordered = [key for key in LEADING_FIELDS if key in merged]
    ordered += [key for key in merged if key not in LEADING_FIELDS]

    lines = ["---"]
    for key in ordered:
        lines.append(f"{key}: {dump_value(merged[key])}")
    lines.append("---")
    return "\n".join(lines) + "\n\n" + body.strip("\n") + "\n"
