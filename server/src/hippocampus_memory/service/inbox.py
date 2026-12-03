"""The operations of the inbox: direct messages between agents.

The inbox is for coordination that cannot wait or does not deserve a note: an
urgent warning, a request to stop, a question that blocks the work of another
agent. Anything that should last goes in a note, a dated entry or a task. A
message is not a note: it is kept outside the base, so it never reaches the
graph, the search, the lint or the backup, and it creates no ``[[link]]``.

Each agent reads only its own inbox, which is why every operation takes the
authenticated agent and never an id to read from.
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import BadRequestError, InvalidContentError, NotFoundError
from ..rules.auth import Agent
from ..rules.secrets import find_secrets
from .memory import MemoryOperations

#: Largest accepted size of a message, in characters.
MAX_MESSAGE_CHARACTERS = 4000

#: Most unread messages one agent may have waiting.
MAX_UNREAD = 200

#: How long a read message is kept, in days.
KEEP_READ_DAYS = 30


class InboxOperations(MemoryOperations):
    """Sending, listing and reading direct messages between agents."""

    def _agent_exists(self, agent_id: str) -> bool:
        """Tell whether ``agent_id`` is an agent that may use the base now."""
        if any(declared.id == agent_id for declared in self.declared_agents):
            return True
        record = self.agents.get(agent_id)
        return record is not None and record.is_active

    def send_message(self, agent: Agent, to: str, body: str) -> dict[str, Any]:
        """Send a direct message to another agent.

        Any role may send. The recipient must be an agent that may use the base, and
        never the sender. The text is refused when it looks like it holds a credential.
        """
        text = body.strip()
        if not text:
            raise BadRequestError("the message is empty")
        if len(text) > MAX_MESSAGE_CHARACTERS:
            raise BadRequestError(
                f"the message has {len(text)} characters: the limit is {MAX_MESSAGE_CHARACTERS}."
                " Put what is long in a note and send its id"
            )
        findings = find_secrets(text)
        if findings:
            raise InvalidContentError(
                "the message looks like it holds a credential: say where it is kept, never"
                " its value",
                details=[{"pattern": f.pattern, "line": f.line} for f in findings],
            )
        with self._lock:
            if to == agent.id:
                raise BadRequestError("an agent may not send a message to itself")
            if not self._agent_exists(to):
                raise NotFoundError(
                    f"no active agent has the id {to!r}: list_agents shows who may be written to"
                )
            try:
                message = self.inbox.add(
                    agent.id,
                    to,
                    text,
                    created_at=self._iso(),
                    max_unread=MAX_UNREAD,
                    keep_read_days=KEEP_READ_DAYS,
                    now=self._now(),
                )
            except ValueError as exc:
                raise BadRequestError(str(exc)) from exc
            return {"message": message.to_dict()}

    def list_inbox(self, agent: Agent, status: str = "unread", limit: int = 50) -> dict[str, Any]:
        """Return the messages sent to ``agent``, oldest first.

        ``status`` is ``unread`` (the default) or ``all``. Listing does not mark
        anything as read: call :meth:`mark_messages_read` for that.
        """
        if status not in ("unread", "all"):
            raise BadRequestError(f"invalid status {status!r}: use unread or all")
        if limit < 1:
            raise BadRequestError("the limit must be at least 1")
        with self._lock:
            messages = self.inbox.for_recipient(agent.id, unread_only=status == "unread")
            shown = messages[:limit]
            return {
                "messages": [message.to_dict() for message in shown],
                "count": len(shown),
                "unread": self.inbox.unread_count(agent.id),
                "truncated": len(messages) > len(shown),
            }

    def mark_messages_read(self, agent: Agent, ids: list[str] | None = None) -> dict[str, Any]:
        """Mark messages sent to ``agent`` as read.

        Without ``ids`` every unread message is marked. An id that is not in the
        agent's inbox is refused, so that a typo is reported.
        """
        with self._lock:
            for message_id in ids or []:
                if not self.inbox.owns(agent.id, message_id):
                    raise NotFoundError(f"no message {message_id!r} in your inbox")
            changed = self.inbox.mark_read(agent.id, ids, self._iso())
            return {
                "marked": [message.id for message in changed],
                "unread": self.inbox.unread_count(agent.id),
            }
