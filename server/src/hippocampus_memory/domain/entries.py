"""Entries of the daily timeline.

A daily note is a list of bullets that start with a clock time, as in
``- 09:41–09:52 Deployed version 1.2 → [[catalogue-deploy]]``. A bullet may be
followed by indented lines, which continue it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .links import extract_links

_ENTRY_RE = re.compile(r"^-\s+(\d{2}:\d{2})(?:\s*[–-]\s*(\d{2}:\d{2}))?\s+(.*)$")


@dataclass
class TimelineEntry:
    """One bullet of a daily note."""

    #: Start time, ``HH:MM``.
    time: str
    #: End time, ``HH:MM``, when the bullet gives an interval.
    end: str | None
    text: str
    #: Ids of the notes the entry points to.
    links: tuple[str, ...] = field(default=())


def parse_daily_entries(body: str) -> list[TimelineEntry]:
    """Return the timed entries of a daily note's body, in order.

    Lines that are not timed bullets are ignored, except indented lines, which
    are appended to the entry above them.
    """
    entries: list[TimelineEntry] = []
    current: TimelineEntry | None = None
    for line in body.splitlines():
        match = _ENTRY_RE.match(line)
        if match:
            current = TimelineEntry(match.group(1), match.group(2), match.group(3).strip())
            entries.append(current)
        elif current is not None and line.startswith((" ", "\t")) and line.strip():
            current.text = f"{current.text} {line.strip()}"
    for entry in entries:
        entry.links = tuple(extract_links(entry.text))
    return entries
