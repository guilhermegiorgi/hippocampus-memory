"""Extraction of ``[[id]]`` links between notes.

Notes refer to each other by ``id``, never by file path. The syntax is
``[[id]]``, with two optional refinements: ``[[id|label]]`` shows a label
instead of the id, and ``[[id#heading]]`` points to a section of the note. Both
are reduced to the bare id.
"""

from __future__ import annotations

import re

_LINK_RE = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")


def strip_code(text: str) -> str:
    """Return ``text`` without fenced blocks and inline code.

    Link syntax shown as an example inside code is not a link. A fenced block
    opens with a line starting with three backticks or tildes and closes with a
    line starting with the same three characters.
    """
    lines: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        marker = line.lstrip()[:3]
        if fence is not None:
            if marker == fence:
                fence = None
            continue
        if marker in ("```", "~~~"):
            fence = marker
            continue
        lines.append(_INLINE_CODE_RE.sub("", line))
    return "\n".join(lines)


def extract_links(text: str) -> list[str]:
    """Return the ids linked from ``text``, in order of first appearance.

    Fenced blocks and inline code are ignored. An empty target, as in ``[[]]``,
    is dropped.
    """
    seen: dict[str, None] = {}
    for match in _LINK_RE.finditer(strip_code(text)):
        target = match.group(1).split("|", 1)[0].split("#", 1)[0].strip()
        if target and target not in seen:
            seen[target] = None
    return list(seen)
