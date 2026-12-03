"""Creating a new, empty base.

A base needs its folder structure, an ``index.md`` that declares its
configuration and a ``.gitignore`` that keeps derived files out of git. The
guide, ``AGENTS.md``, is not created here: it is the document that defines the
base, and it is copied from the repository so that every base carries the same
guide.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from .domain.layout import TYPES_FILENAME, Layout

#: Lines written to the ``.gitignore`` of a new base.
IGNORED_LINES = ("# Files rebuilt by the memory service", ".hippocampus/")

#: File that keeps an empty folder in git.
KEEP_FILE = ".gitkeep"

#: Types this base adds to those of the guide. Written commented, as an example.
_TYPES_EXAMPLE = """\
# Types of note this base has in addition to those of the guide, one per entry.
# Each one has a name and a folder; the other fields are optional. Remove the
# leading "# " from an entry to use it, or write your own.
#
# - type: client
#   folder: entities/clients
#   max_bytes: 2048
# - type: meeting
#   folder: timeline/meetings
#   required: [date]
#   references: [project]
"""

_INDEX_SKELETON = """\
---
id: index
type: index
owner: <id of the note about the person who owns this base>
language: <language the notes are written in>
timezone: <IANA timezone of the times written in notes, such as America/Sao_Paulo>
curator: <id of the agent that keeps this base accurate>
aliases: [home, overview]
---
# <Name of this base>

This base was created on {today} and is not configured yet. The values between
`<` and `>` are the owner's decisions and must not be filled in by inference.

<Who owns this base and what it is for.>

**Agents:** <id of each agent that writes here, with its role>.
**Privacy:** <what must never enter this base>.
**Active workstreams:** none.
**Decisions for the whole base:** none.
**Map:** empty on {today}.
"""


def create_base(root: Path, *, today: dt.date | None = None) -> list[Path]:
    """Create the folder structure of a base at ``root``.

    No note is ever changed. The only file that may change is ``.gitignore``,
    which receives the line that keeps derived files out of git when it lacks
    it. The folders that hold notes of a type appearing on demand are left for
    the first note of that type. Returns the paths that were created or
    changed.
    """
    date = today or dt.date.today()
    created: list[Path] = []
    root.mkdir(parents=True, exist_ok=True)

    for folder in Layout.default().starter_folders:
        path = root / folder
        if not path.exists():
            path.mkdir(parents=True)
            created.append(path)
        if not any(path.iterdir()):
            keep = path / KEEP_FILE
            keep.touch()
            created.append(keep)

    index = root / "index.md"
    if not index.exists():
        index.write_text(_INDEX_SKELETON.format(today=date.isoformat()), encoding="utf-8")
        created.append(index)

    types = root / TYPES_FILENAME
    if not types.exists():
        types.write_text(_TYPES_EXAMPLE, encoding="utf-8")
        created.append(types)

    ignore = root / ".gitignore"
    text = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    if ".hippocampus/" not in text.split():
        heading, _, _ = text.partition("# Files rebuilt by the memory service")
        ignore.write_text(
            f"{heading.rstrip()}\n" + "\n".join(IGNORED_LINES) + "\n", encoding="utf-8"
        )
        if ignore not in created:
            created.append(ignore)
    return created
