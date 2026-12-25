"""Direct messages between agents, kept in a JSON file outside the base.

The inbox is for urgent, one-off coordination between agents: "stop that job",
"the token you were given was exposed", "I am taking that task now". What is
worth keeping belongs in a note, where it is linked and searchable. For that
reason the messages are not notes and are kept apart from the base: they are
not in the search index, not in the graph, not checked by the lint, not
committed to git and not pushed by the backup. They follow the same precedent
as the agents created through the service (:mod:`.agents`): state of the
service, in its own file.

The file is written atomically, readable by its owner only, and is never
rebuilt: if it is lost, the pending messages are lost with it. Read messages
are dropped after a while, so that the file does not grow without bound.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets as stdlib_secrets
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..domain.errors import StorageError

#: Format version of the file, for a later change of layout.
STORE_VERSION = 1

#: Prefix of the id of a message.
MESSAGE_PREFIX = "msg-"


@dataclass(frozen=True)
class Message:
    """A direct message from one agent to another."""

    id: str
    #: Id of the agent that sent it.
    sender: str
    #: Id of the agent that receives it.
    recipient: str
    body: str
    #: When it was sent, as an ISO timestamp.
    created_at: str
    #: When the recipient marked it as read, as an ISO timestamp, or ``None``.
    read_at: str | None = None
    #: The project the message is about, when the sender named one. It decides
    #: which of the recipient's sessions is shown it first, and nothing else.
    scope: str | None = None
    #: The session of the recipient the message is addressed to, when the
    #: sender named one. Only that session is shown it first; the others of
    #: the same agent see it set apart.
    session: str | None = None
    #: What the session that sent it declared about itself: its project, the
    #: function it acts under and its label. It says which of the sender's
    #: sessions wrote, and where an answer goes; it proves nothing.
    from_scope: str | None = None
    from_persona: str | None = None
    from_session: str | None = None

    @property
    def is_read(self) -> bool:
        """Tell whether the recipient already read it."""
        return self.read_at is not None

    def to_dict(self) -> dict[str, Any]:
        """Return the message as sent to callers."""
        return {
            "id": self.id,
            "from": self.sender,
            "to": self.recipient,
            "body": self.body,
            "created_at": self.created_at,
            "read": self.is_read,
            "read_at": self.read_at,
            "scope": self.scope,
            "session": self.session,
            "from_scope": self.from_scope,
            "from_persona": self.from_persona,
            "from_session": self.from_session,
        }


class InboxStore:
    """The messages between agents, persisted in one JSON file.

    With ``path`` set to ``None`` the messages live in memory only, which is
    what an embedded service or a test wants.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self._messages: list[Message] = []
        self._load()

    def _load(self) -> None:
        """Read the file. A missing file means no message was sent yet."""
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._messages = [
                Message(
                    id=item["id"],
                    sender=item["sender"],
                    recipient=item["recipient"],
                    body=item["body"],
                    created_at=item["created_at"],
                    read_at=item.get("read_at"),
                    # Messages stored before scopes existed simply have none.
                    scope=item.get("scope"),
                    # Likewise for sessions.
                    session=item.get("session"),
                    # And for what the sender declared.
                    from_scope=item.get("from_scope"),
                    from_persona=item.get("from_persona"),
                    from_session=item.get("from_session"),
                )
                for item in data["messages"]
            ]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise StorageError(f"cannot read the inbox file {self.path}: {exc}") from exc

    # -- Reading -----------------------------------------------------------

    def for_recipient(self, agent_id: str, *, unread_only: bool = False) -> list[Message]:
        """Return the messages sent to ``agent_id``, oldest first."""
        with self._lock:
            return [
                message
                for message in self._messages
                if message.recipient == agent_id and not (unread_only and message.is_read)
            ]

    def every_message(self) -> list[Message]:
        """Return every message kept, to any agent, oldest first."""
        with self._lock:
            return list(self._messages)

    def unread_count(self, agent_id: str) -> int:
        """Return how many messages to ``agent_id`` are still unread."""
        return len(self.for_recipient(agent_id, unread_only=True))

    # -- Changing ----------------------------------------------------------

    def add(
        self,
        sender: str,
        recipient: str,
        body: str,
        *,
        created_at: str,
        max_unread: int,
        keep_read_days: int,
        now: dt.datetime,
        scope: str | None = None,
        session: str | None = None,
        from_scope: str | None = None,
        from_persona: str | None = None,
        from_session: str | None = None,
    ) -> Message:
        """Store a new message and return it.

        Read messages older than ``keep_read_days`` are dropped first. Raises
        ``ValueError`` when the recipient already has ``max_unread`` unread
        messages, which keeps one agent from flooding another.
        """
        with self._lock:
            self._drop_old_read(now, keep_read_days)
            if self.unread_count(recipient) >= max_unread:
                raise ValueError(
                    f"{recipient!r} already has {max_unread} unread messages;"
                    " wait for it to read them"
                )
            message = Message(
                id=MESSAGE_PREFIX + stdlib_secrets.token_hex(6),
                sender=sender,
                recipient=recipient,
                body=body,
                created_at=created_at,
                scope=scope,
                session=session,
                from_scope=from_scope,
                from_persona=from_persona,
                from_session=from_session,
            )
            self._messages.append(message)
            self._save()
            return message

    def mark_read(self, agent_id: str, ids: list[str] | None, read_at: str) -> list[Message]:
        """Mark messages to ``agent_id`` as read and return those that changed.

        With ``ids`` set to ``None`` every unread message of the agent is marked.
        An id that is not the agent's, or that does not exist, is ignored.
        """
        with self._lock:
            changed: list[Message] = []
            for position, message in enumerate(self._messages):
                if message.recipient != agent_id or message.is_read:
                    continue
                if ids is not None and message.id not in ids:
                    continue
                updated = Message(**{**asdict(message), "read_at": read_at})
                self._messages[position] = updated
                changed.append(updated)
            if changed:
                self._save()
            return changed

    def owns(self, agent_id: str, message_id: str) -> bool:
        """Tell whether ``message_id`` is a message sent to ``agent_id``."""
        with self._lock:
            return any(
                message.id == message_id and message.recipient == agent_id
                for message in self._messages
            )

    def _drop_old_read(self, now: dt.datetime, keep_read_days: int) -> None:
        """Forget read messages older than ``keep_read_days``."""
        limit = now - dt.timedelta(days=keep_read_days)
        kept = []
        for message in self._messages:
            if message.read_at is not None:
                try:
                    if dt.datetime.fromisoformat(message.read_at) < limit:
                        continue
                except ValueError:
                    pass
            kept.append(message)
        self._messages = kept

    def _save(self) -> None:
        """Write the file atomically, readable by its owner only."""
        if self.path is None:
            return
        payload = {"version": STORE_VERSION, "messages": [asdict(m) for m in self._messages]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", text=True
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o600)
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
