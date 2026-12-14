"""Which passage of a note answers a search.

A search that returns a whole note leaves the agent to read it all to find the
part that answers. That costs context on every question, and a long workstream
or a task with months of dated entries is exactly the note most often found.
So each hit carries the passage that answers: the block of the note where the
words of the query are, the heading of the section it sits under, and the
other sections that mention them too — a warning that the answer may not be
the whole story.

A block is what a reader takes as one thought: a paragraph, or one top-level
item of a list with whatever is indented under it. A dated entry is such an
item, so a search on a task finds the entry that matters, not the whole log.

Words are compared by their form, as :mod:`..domain.words` says: ``decisão``
and ``decisões`` are one word.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..domain.words import WORD_RE as _WORD_RE
from ..domain.words import stem, stems_of

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_ITEM_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")

#: Longest passage returned, in characters. A longer block is cut around the
#: first word of the query it holds.
PASSAGE_CHARACTERS = 600

#: Most other sections named as also mentioning the words.
MAX_OTHER_SECTIONS = 5


@dataclass(frozen=True)
class Block:
    """One thought of a note: a paragraph or a top-level list item."""

    #: The headings the block sits under, outermost first, joined by " > ".
    section: str | None
    text: str
    #: Where the block starts in the body, in characters.
    start: int


def split_blocks(body: str) -> list[Block]:
    """Cut a note's body into blocks, each with the section it sits under.

    Headings are not blocks: they name the section of the blocks that follow.
    A fenced code block stays inside the block it belongs to.
    """
    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    current: list[str] = []
    current_start = 0
    fenced = False
    position = 0

    def section() -> str | None:
        return " > ".join(title for _, title in headings) or None

    def close() -> None:
        text = "\n".join(current).strip()
        if text:
            blocks.append(Block(section(), text, current_start))
        current.clear()

    for line in body.splitlines(keepends=True):
        stripped = line.rstrip("\n")
        if stripped.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else _HEADING_RE.match(stripped)
        if heading:
            close()
            level = len(heading.group(1))
            headings = [(lvl, title) for lvl, title in headings if lvl < level]
            headings.append((level, heading.group(2)))
        elif not fenced and not stripped.strip():
            close()
        elif not fenced and _ITEM_RE.match(stripped) and current:
            # A new top-level item ends the block before it.
            close()
            current_start = position
            current.append(stripped)
        else:
            if not current:
                current_start = position
            current.append(stripped)
        position += len(line)
    close()
    return blocks


def best_passage(body: str, query: str, chunk: str | None = None) -> dict[str, object] | None:
    """Return the passage of ``body`` that answers ``query``, or ``None`` for an empty body.

    The block holding the most words of the query wins; among equals, the one
    holding them most often, then the first. Without any word of the query in
    the body — a note found by meaning in other words — the block where the
    matching ``chunk`` starts is taken, and failing that the first block, which
    defines the note.

    The answer says how it was chosen in ``matched``: ``words``, ``meaning`` or
    ``start``. ``other_sections`` names the other sections holding words of
    the query, a sign that the passage may not be the whole answer.
    """
    blocks = split_blocks(body)
    if not blocks:
        return None
    wanted = set(stems_of(query))
    scored = []
    for index, block in enumerate(blocks):
        found = [stem(word) for word in _WORD_RE.findall(block.text)]
        distinct = len(wanted.intersection(found))
        total = sum(1 for word in found if word in wanted)
        scored.append((distinct, total, -index))
    best = max(range(len(blocks)), key=lambda i: scored[i])
    if scored[best][0] > 0:
        matched = "words"
    else:
        best = _block_of_chunk(blocks, body, chunk)
        matched = "meaning" if best is not None else "start"
        best = best or 0
    chosen = blocks[best]
    others: list[str] = []
    for index, block in enumerate(blocks):
        if index == best or scored[index][0] == 0 or block.section is None:
            continue
        if block.section != chosen.section and block.section not in others:
            others.append(block.section)
    return {
        "section": chosen.section,
        "text": _window(chosen.text, wanted),
        "matched": matched,
        "other_sections": others[:MAX_OTHER_SECTIONS],
    }


def _block_of_chunk(blocks: list[Block], body: str, chunk: str | None) -> int | None:
    """Return the block where ``chunk`` starts in ``body``, or ``None``."""
    if not chunk:
        return None
    first = next((line.strip() for line in chunk.splitlines() if line.strip()), "")
    at = body.find(first[:80]) if first else -1
    if at < 0:
        return None
    candidates = [index for index, block in enumerate(blocks) if block.start <= at]
    return candidates[-1] if candidates else None


def _window(text: str, wanted: set[str]) -> str:
    """Return ``text``, or the part of it around the first wanted word when too long."""
    if len(text) <= PASSAGE_CHARACTERS:
        return text
    start = 0
    for match in _WORD_RE.finditer(text):
        if stem(match.group()) in wanted:
            start = max(0, match.start() - PASSAGE_CHARACTERS // 4)
            break
    piece = text[start : start + PASSAGE_CHARACTERS].strip()
    prefix = "…" if start > 0 else ""
    suffix = "…" if start + PASSAGE_CHARACTERS < len(text) else ""
    return f"{prefix}{piece}{suffix}"
