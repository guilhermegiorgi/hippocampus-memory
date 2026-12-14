"""What in the base waits for a person to confirm it.

Agents mark what they did not see: ``(inferred)``, ``appears to``,
``unverified``. A fact carries the day it was last checked, and two notes that
disagree say so in ``contradicts``. Each of these is a claim the base is not
sure of, and nothing brought them back to the owner: they stayed in the text
and were read later as if they were true.

The review queue gathers them, one item per claim, so that the owner or the
curator can confirm or reject each one.

An item is resolved by a dated entry in its own note, which carries the key of
the item: ``review:<key> confirmed: …``. The original text is never rewritten
(the record of another agent is corrected with a new dated item, as the guide
asks), and the queue skips every item whose key is already in its note. So the
queue needs no state of its own: the base remembers what was reviewed.

Three kinds of item:

- ``inferred``: a block of a note holding a mark of inference.
- ``stale-fact``: a fact never verified, or verified longer ago than
  :data:`FACT_MAX_AGE_DAYS`.
- ``contradiction``: a note that declares it contradicts others. It is listed,
  not resolved here: a decision of source of truth settles it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from typing import Any

from ..domain.layout import FINISHED_STATUSES
from ..domain.notes import Note, body_without_title
from ..domain.timeutil import is_date
from .passages import split_blocks

#: Marks that say a claim was not seen by the agent that wrote it.
MARKS = re.compile(
    r"\binferred\b|\bappears to\b|\bunverified\b|\binferid[oa]s?\b|\bnão confirmad[oa]\b",
    re.IGNORECASE,
)

#: Types never reviewed: the narrative layer is history, and a correction to
#: it is a new item, never a review of the old one.
SKIPPED_TYPES = frozenset({"timeline-daily", "timeline-monthly", "comms", "index"})

#: Days after which a verified fact is due to be checked again.
FACT_MAX_AGE_DAYS = 90

#: The kinds of item, in the order the queue lists them.
KINDS = ("contradiction", "stale-fact", "inferred")

#: Longest text of an item, in characters.
ITEM_CHARACTERS = 400

_RESOLVED = re.compile(r"review:([0-9a-f]{10})\b")


def review_key(note_id: str, kind: str, text: str) -> str:
    """Return the key of an item: stable while its note and its text stay the same."""
    normalized = " ".join(text.split())
    return hashlib.sha256(f"{note_id}\n{kind}\n{normalized}".encode()).hexdigest()[:10]


def resolved_keys(body: str) -> set[str]:
    """Return the keys of the items already reviewed in a note."""
    return set(_RESOLVED.findall(body))


def items_of(note: Note, today: dt.date) -> list[dict[str, Any]]:
    """Return the items of one note still waiting for review."""
    if note.type in SKIPPED_TYPES:
        return []
    if note.type == "task" and note.status in FINISHED_STATUSES:
        return []
    done = resolved_keys(note.body)
    found: list[dict[str, Any]] = []

    contradicts = note.frontmatter.get("contradicts")
    if isinstance(contradicts, (list, tuple)) and contradicts:
        others = ", ".join(str(item) for item in contradicts)
        found.append(
            _item(
                note,
                "contradiction",
                None,
                f"contradicts: {others}",
                "Settle it with a decision of source of truth, then remove `contradicts`.",
            )
        )

    if note.type == "fact":
        verified = str(note.frontmatter.get("verified") or "").strip()
        stale = (
            not is_date(verified)
            or (today - dt.date.fromisoformat(verified)).days > FACT_MAX_AGE_DAYS
        )
        if stale:
            found.append(
                _item(
                    note,
                    "stale-fact",
                    None,
                    f"verified: {verified or 'never'}",
                    "Confirm that it still holds (sets `verified` to today), or reject it.",
                )
            )

    for block in split_blocks(body_without_title(note.body)):
        if "review:" in block.text or not MARKS.search(block.text):
            continue
        found.append(
            _item(
                note,
                "inferred",
                block.section,
                block.text,
                "Confirm the claim with the owner, or reject it.",
            )
        )
    return [item for item in found if item["key"] not in done]


def _item(note: Note, kind: str, section: str | None, text: str, hint: str) -> dict[str, Any]:
    shown = text if len(text) <= ITEM_CHARACTERS else text[: ITEM_CHARACTERS - 1] + "…"
    return {
        "key": review_key(note.id, kind, text),
        "kind": kind,
        "note": note.id,
        "type": note.type,
        "title": note.title,
        "section": section,
        "text": shown,
        "hint": hint,
    }
