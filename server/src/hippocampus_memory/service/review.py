"""The review queue: claims the base is not sure of, for the owner to settle.

The rules of what enters the queue, and how an item is known to be resolved,
live in :mod:`..rules.review`. This module lists the queue and resolves one
item at a time, by writing a dated entry in the item's note.
"""

from __future__ import annotations

import re
from typing import Any

from ..domain.errors import BadRequestError, NotFoundError, PermissionDeniedError
from ..domain.identity import Agent
from ..domain.notes import render_note
from ..domain.timeutil import timestamp
from ..rules.auth import Role
from ..rules.review import KINDS, items_of
from ..rules.signature import sign
from ..rules.validation import validate_text
from .memory import MemoryOperations

#: What may be done with an item, and how the entry says it.
ACTIONS = {
    "confirm": "confirmed",
    "reject": "rejected",
    "dismiss": "dismissed (not a claim to review)",
}

#: Longest quote of the item kept in the entry that resolves it.
_QUOTE_CHARACTERS = 160

_LINK = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")


class ReviewOperations(MemoryOperations):
    """Listing and resolving the claims that wait for review."""

    def list_review(
        self, kind: str | None = None, note_type: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """Return the claims of the base that wait for review.

        Any role may read the queue; only the owner and the curator resolve it.
        Items come contradictions first, then facts due for a check, then
        inferences, each group in the order of the notes' paths.
        """
        if kind is not None and kind not in KINDS:
            raise BadRequestError(f"invalid kind {kind!r}: use one of {', '.join(KINDS)}")
        if note_type is not None:
            self._check_type(note_type)
        if limit < 1:
            raise BadRequestError("the limit must be at least 1")
        with self._lock:
            items = self._review_items()
        counts = {name: sum(1 for item in items if item["kind"] == name) for name in KINDS}
        chosen = [
            item
            for item in items
            if (kind is None or item["kind"] == kind)
            and (note_type is None or item["type"] == note_type)
        ]
        return {
            "items": chosen[:limit],
            "count": len(chosen[:limit]),
            "total": len(chosen),
            "by_kind": counts,
            "truncated": len(chosen) > limit,
        }

    def resolve_review(self, agent: Agent, key: str, action: str, note: str) -> dict[str, Any]:
        """Settle one item of the queue, by a dated entry in its note.

        ``confirm`` says the claim holds, ``reject`` that it does not, and
        ``dismiss`` that the text is not a claim at all (an instruction that
        happens to say "inferred", for instance). ``note`` says who confirmed it
        and how, and is required: the entry is the record of the review.

        The text of the claim is never rewritten. Confirming a fact also sets
        its ``verified`` to today. A contradiction is not resolved here: a
        decision of source of truth settles it.
        """
        if action not in ACTIONS:
            raise BadRequestError(f"invalid action {action!r}: use one of {', '.join(ACTIONS)}")
        reason = (note or "").strip()
        if not reason:
            raise BadRequestError("a review is recorded with a note saying who settled it and how")
        if agent.role not in (Role.OWNER, Role.CURATOR):
            raise PermissionDeniedError("only the owner or the curator resolves the review queue")
        with self._lock:
            item = next((found for found in self._review_items() if found["key"] == key), None)
            if item is None:
                raise NotFoundError(
                    f"no item {key!r} waits for review: list_review shows the queue"
                )
            if item["kind"] == "contradiction":
                raise BadRequestError(
                    "a contradiction is settled by a decision of source of truth, then by"
                    " removing `contradicts` from the note; it is not resolved here"
                )
            now = self._now()
            quote = _quote(item["text"])
            text = f"review:{key} {ACTIONS[action]}: «{quote}» — {reason}"
            self._reject(validate_text(text, self._known_ids(), self.limits.max_entry_bytes))
            target = self._load(item["note"])
            raw = target.raw
            if item["kind"] == "stale-fact" and action == "confirm":
                fields = {
                    key_: value
                    for key_, value in target.frontmatter.items()
                    if key_ not in ("id", "type")
                }
                fields["verified"] = now.date().isoformat()
                raw = render_note(target.id, target.type, fields, target.body)
            entry = f"- {timestamp(now)} {text} ({sign(agent)})"
            self.base.write(target.relative_path, raw.rstrip("\n") + "\n" + entry + "\n")
            result = self._after_write(
                target.relative_path,
                f"resolve_review: {target.id}",
                agent,
                change=self._entry_change(target, text),
                entry=entry,
            )
            result["item"] = item
            return result

    def _review_items(self) -> list[dict[str, Any]]:
        """Return every item waiting for review. Call inside the lock."""
        self._sync()
        today = self._now().date()
        items: list[dict[str, Any]] = []
        for meta in self.index.all():
            items.extend(items_of(self.base.load(meta.relative_path), today))
        order = {name: position for position, name in enumerate(KINDS)}
        return sorted(items, key=lambda item: order[item["kind"]])


def _quote(text: str) -> str:
    """Return a short quote of an item, with links turned to plain ids."""
    plain = " ".join(_LINK.sub(r"\1", text).split()).replace("«", '"').replace("»", '"')
    if len(plain) <= _QUOTE_CHARACTERS:
        return plain
    return plain[: _QUOTE_CHARACTERS - 1] + "…"
