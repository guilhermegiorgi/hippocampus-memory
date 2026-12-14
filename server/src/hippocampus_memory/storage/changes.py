"""The ordered log of what changed, kept in a file outside the base.

An agent that polls the service has no way of asking "what is new since I last
looked". It can list the tasks, read the inbox and search the notes, but each
of those answers the present, not the difference, and an agent that wants the
difference has to hold a copy of the present and compare. A squad that routes
work to the right session needs the difference, and needs it in one ordered
stream: a message, a task and a dated entry are three places to watch, and
watching three places means three races.

This is that stream. Every write that the service accepts leaves one row here,
in the order the writes were accepted, and a reader walks it with a cursor.

What this is **not**: it is not the history of the base. The history is the git
log, which holds the content of every change and is never pruned. This holds
only a short summary of each change, long enough for a reader to decide
whether to go and read the thing itself, and only for the most recent ones.
Like the inbox (:mod:`.inbox`) and the agents created through the service
(:mod:`.agents`), it is state of the service: it is not a note, not in the
search index, not in the graph, not checked by the lint, not committed to git
and not pushed by the backup.

Two things make a cursor safe to resume with, and both are written in the file
rather than derived from the rows that happen to be kept:

- **The sequence** is a counter that only goes up, over the life of the file.
  It is not a clock: clocks repeat when one is set back, and two writes in the
  same second would be indistinguishable.
- **The epoch** is a random mark given to the file when it is created. It
  appears in every cursor, so a reader that comes back to a file that was lost
  and made again is told that its cursor belongs to a feed that no longer
  exists, instead of silently resuming in the middle of a sequence that
  restarted.

A reader that falls behind further than what is kept is told so as well. The
one thing this must never do is let a reader believe it has seen everything
when a row went by unread.
"""

from __future__ import annotations

import json
import os
import secrets as stdlib_secrets
import tempfile
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from ..domain.errors import StorageError

#: Format version of the file, for a later change of layout.
STORE_VERSION = 1

#: How many rows are kept before the oldest are dropped.
DEFAULT_KEPT = 5000

#: What separates the epoch from the sequence in a cursor.
CURSOR_SEPARATOR = "."

#: What a change may be about. ``note`` is a whole note written or replaced,
#: ``entry`` a dated entry added to one, ``task`` a task created or changed,
#: and ``message`` a direct message between agents.
KINDS = ("note", "entry", "task", "message")


@dataclass(frozen=True)
class Change:
    """One accepted write, as a reader sees it.

    It carries what is needed to route the change and to decide whether to go
    and read the thing itself — never the thing itself. A message's body in
    particular never appears here: the recipient reads it with ``list_inbox``.
    """

    #: Position in the feed. Only the cursor built from it leaves the service.
    seq: int
    #: What the change is about: one of :data:`KINDS`.
    kind: str
    #: Id of what changed: a note id, a task id or a message id.
    id: str
    #: Id of the agent that made the change.
    agent: str
    #: When it was accepted, as an ISO timestamp.
    created_at: str
    #: A short line saying what it was. Never the body of what changed.
    title: str = ""
    #: The agent the change is addressed to: the recipient of a message, the
    #: assignee of a task. ``None`` when it is addressed to no one.
    to: str | None = None
    #: Id of the task the change is about, when there is one. For a change of
    #: kind ``task`` this is the same as ``id``; for a dated entry added to a
    #: task it is the task the entry landed on.
    task: str | None = None
    #: The projects the change belongs to, as the task or its workstream
    #: declares them. Empty when it names none.
    scopes: list[str] = field(default_factory=list)
    #: The persona the change was declared under, when there is one.
    persona: str | None = None
    #: Id of the workstream the change belongs to: the workstream itself, the
    #: one a task or a note declares, or ``None`` when it belongs to none. It
    #: is how work that lives in no repository is routed, since such work has
    #: no project path to give.
    workstream: str | None = None
    #: The session of the recipient a message is addressed to, when the sender
    #: named one, so that a reader routing to sessions knows which one it is for.
    session: str | None = None

    @property
    def scope(self) -> str | None:
        """The first project the change names, or ``None`` when it names none.

        A reader that routes to one session wants one answer; a reader that
        wants them all reads :attr:`scopes`.
        """
        return self.scopes[0] if self.scopes else None

    def to_dict(self) -> dict[str, Any]:
        """Return the change as sent to callers, without its raw position."""
        return {
            "id": self.id,
            "kind": self.kind,
            "agent": self.agent,
            "to": self.to,
            "task": self.task,
            "scope": self.scope,
            "scopes": list(self.scopes),
            "persona": self.persona,
            "workstream": self.workstream,
            "session": self.session,
            "title": self.title,
            "created_at": self.created_at,
        }


class ChangeLog:
    """The ordered log of accepted writes, persisted in one JSON file.

    With ``path`` set to ``None`` the rows live in memory only, which is what
    an embedded service or a test wants. The file is written atomically and
    readable by its owner only, like the inbox.
    """

    def __init__(self, path: Path | None = None, kept: int = DEFAULT_KEPT) -> None:
        self.path = Path(path) if path is not None else None
        #: How many rows are kept before the oldest are dropped.
        self.kept = max(1, int(kept))
        self._lock = threading.Lock()
        self._changes: list[Change] = []
        self._next_seq = 1
        self._epoch = ""
        self._loaded = False

    # -- Reading ----------------------------------------------------------------

    @property
    def epoch(self) -> str:
        """The mark of this file, which appears in every cursor it hands out."""
        with self._lock:
            self._load()
            return self._epoch

    def cursor(self, seq: int) -> str:
        """Return the opaque cursor that stands for position ``seq``."""
        return f"{self.epoch}{CURSOR_SEPARATOR}{seq}"

    def latest_cursor(self) -> str:
        """Return the cursor that means "everything up to now"."""
        with self._lock:
            self._load()
            return f"{self._epoch}{CURSOR_SEPARATOR}{self._next_seq - 1}"

    def since(self, cursor: str | None, limit: int) -> tuple[list[Change], str, bool]:
        """Return the changes after ``cursor``, the next cursor and whether a gap was crossed.

        The next cursor is the position of the last row **looked at**, not of
        the last row returned: a page made only of messages addressed to other
        agents is filtered by the caller, and a cursor that stood for the last
        row returned would leave such a reader asking for the same page for
        ever.

        A gap is reported when the cursor belongs to another epoch, or when it
        is older than the oldest row still kept. In both cases the reader
        resumes from the oldest row there is, and is told that something it
        never saw is gone. A cursor that is simply malformed is refused by the
        caller, not here.
        """
        with self._lock:
            self._load()
            start, gap = self._start_from(cursor)
            page = [change for change in self._changes if change.seq > start][: max(1, int(limit))]
            if page:
                return list(page), f"{self._epoch}{CURSOR_SEPARATOR}{page[-1].seq}", gap
            highest = max(start, self._next_seq - 1)
            return [], f"{self._epoch}{CURSOR_SEPARATOR}{highest}", gap

    # -- Writing ----------------------------------------------------------------

    def record(self, change: Change) -> Change:
        """Give ``change`` the next position, append it and save the file.

        The position is assigned and the row appended in one step, under this
        store's own lock, and the caller only calls this once the write it
        describes has been accepted. A position handed out before the write
        went through would let a reader walk past a row that appears later,
        and a row walked past is lost for good.
        """
        with self._lock:
            self._load()
            recorded = replace(change, seq=self._next_seq)
            self._next_seq += 1
            self._changes.append(recorded)
            if len(self._changes) > self.kept:
                del self._changes[: len(self._changes) - self.kept]
            self._save()
            return recorded

    # -- The file ---------------------------------------------------------------

    def _start_from(self, cursor: str | None) -> tuple[int, bool]:
        """Return the position to resume after, and whether a gap was crossed.

        Without a cursor the reader starts at the end rather than at the
        beginning: a first poll is a reader saying hello, and answering it with
        every row still kept would deliver work that was handled hours ago.
        """
        if cursor is None:
            return self._next_seq - 1, False
        epoch, _, raw = cursor.rpartition(CURSOR_SEPARATOR)
        oldest = self._changes[0].seq if self._changes else self._next_seq
        if epoch != self._epoch or not raw.isdigit():
            return oldest - 1, True
        seq = int(raw)
        if seq < oldest - 1:
            return oldest - 1, True
        return seq, False

    def _load(self) -> None:
        """Read the file the first time it is needed. Call inside the lock."""
        if self._loaded:
            return
        self._loaded = True
        self._epoch = stdlib_secrets.token_hex(4)
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != STORE_VERSION:
                return
            epoch = str(data.get("epoch") or "").strip()
            rows = data.get("changes")
            if not epoch or not isinstance(rows, list):
                return
            kept = [self._row(row) for row in rows]
            self._changes = [change for change in kept if change is not None]
            self._epoch = epoch
            self._next_seq = max(
                int(data.get("next_seq") or 1),
                (self._changes[-1].seq + 1) if self._changes else 1,
            )
        except (OSError, ValueError) as exc:
            raise StorageError(f"cannot read the change log {self.path}: {exc}") from exc

    @staticmethod
    def _row(row: Any) -> Change | None:
        """Turn one row of the file into a change, dropping one that is damaged.

        A damaged row is dropped rather than refused: this file is a tail of
        recent writes, and a reader that loses one row is better served than a
        service that will not start.
        """
        if not isinstance(row, dict):
            return None
        try:
            return Change(
                seq=int(row["seq"]),
                kind=str(row["kind"]),
                id=str(row["id"]),
                agent=str(row["agent"]),
                created_at=str(row["created_at"]),
                title=str(row.get("title") or ""),
                to=row.get("to"),
                task=row.get("task"),
                scopes=[str(scope) for scope in row.get("scopes") or []],
                persona=row.get("persona"),
                workstream=row.get("workstream"),
                session=row.get("session"),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def _save(self) -> None:
        """Write the file atomically, readable by its owner only. Call inside the lock."""
        if self.path is None:
            return
        data = {
            "version": STORE_VERSION,
            "epoch": self._epoch,
            "next_seq": self._next_seq,
            "changes": [asdict(change) for change in self._changes],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", text=True
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except OSError as exc:
            Path(temporary).unlink(missing_ok=True)
            raise StorageError(f"cannot write the change log {self.path}: {exc}") from exc
