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

import datetime as dt
from typing import Any

from ..domain.errors import (
    BadRequestError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from ..rules.auth import Agent, Role
from ..rules.scope import matches_any, normalize_scope
from ..rules.secrets import find_secrets
from .memory import MemoryOperations

#: Largest accepted size of a message, in characters.
MAX_MESSAGE_CHARACTERS = 4000

#: Most unread messages one agent may have waiting.
MAX_UNREAD = 200

#: How long a read message is kept, in days.
KEEP_READ_DAYS = 30


def _instant(stamp: str) -> dt.datetime:
    """Read an ISO timestamp, so that stamps in different offsets compare by instant."""
    return dt.datetime.fromisoformat(stamp)


class InboxOperations(MemoryOperations):
    """Sending, listing and reading direct messages between agents."""

    def _agent_exists(self, agent_id: str) -> bool:
        """Tell whether ``agent_id`` is an agent that may use the base now."""
        if any(declared.id == agent_id for declared in self.declared_agents):
            return True
        record = self.agents.get(agent_id)
        return record is not None and record.is_active

    def send_message(
        self, agent: Agent, to: str, body: str, scope: str | None = None
    ) -> dict[str, Any]:
        """Send a direct message to another agent.

        Any role may send. The recipient must be an agent that may use the base, and
        never the sender. The text is refused when it looks like it holds a credential.

        ``scope`` is the project the message is about, which decides which of
        the recipient's sessions sees it first when one token serves several.
        It is always said on purpose and never taken from the sender: the
        project the sender works in is not the project the reader works in.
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
                    scope=self._check_scope(scope),
                )
            except ValueError as exc:
                raise BadRequestError(str(exc)) from exc
            # The feed carries that a message arrived and for whom, never what
            # it says: the body is the recipient's to read, with `list_inbox`.
            self._record_change(
                kind="message",
                changed_id=message.id,
                agent=agent,
                title=f"message from {agent.id}",
                to=message.recipient,
                scopes=[message.scope] if message.scope else [],
            )
            return {"message": message.to_dict()}

    def list_inbox(
        self,
        agent: Agent,
        status: str = "unread",
        limit: int = 50,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Return the messages sent to ``agent``, oldest first.

        ``status`` is ``unread`` (the default) or ``all``. Listing does not mark
        anything as read: call :meth:`mark_messages_read` for that.

        ``scope`` is the project the caller is working on. With one,
        ``messages`` holds what is about that project and what names none, and
        ``other_scopes`` holds the rest, addressed to the same agent in
        another project. The rest is set apart, never dropped: an inbox that
        swallows a message is worse than one that shows too much.
        """
        if status not in ("unread", "all"):
            raise BadRequestError(f"invalid status {status!r}: use unread or all")
        if limit < 1:
            raise BadRequestError("the limit must be at least 1")
        with self._lock:
            messages = self.inbox.for_recipient(agent.id, unread_only=status == "unread")
            session = normalize_scope(scope)
            elsewhere = []
            if session is not None:
                here = [m for m in messages if not m.scope or matches_any(session, [m.scope])]
                elsewhere = [m for m in messages if m not in here]
                messages = here
            shown = messages[:limit]
            listed: dict[str, Any] = {
                "messages": [message.to_dict() for message in shown],
                "count": len(shown),
                "unread": self.inbox.unread_count(agent.id),
                "truncated": len(messages) > len(shown),
            }
            if session is not None:
                listed["scope"] = session
                listed["other_scopes"] = [message.to_dict() for message in elsewhere[:limit]]
                listed["unread_here"] = sum(1 for message in messages if not message.is_read)
            return listed

    def list_all_inboxes(
        self,
        agent: Agent,
        status: str = "unread",
        limit: int = 200,
        to: str | None = None,
    ) -> dict[str, Any]:
        """Return the messages waiting in every agent's inbox, for the owner only.

        It lets the owner see whether the agents are reading what they are sent,
        or whether something sits unread. It only reads: nothing is marked as
        read, and the caller's session scope filters nothing, because the point
        is the whole picture.

        ``messages`` is oldest first and filtered by ``status`` (``unread`` by
        default, or ``all``) and by ``to``. ``agents`` has one line per
        recipient with how many messages wait, since when the oldest waits and
        when it last read one, counted over everything kept whatever ``status``
        says. Read messages are kept for :data:`KEEP_READ_DAYS` days only, so
        ``last_read_at`` is ``None`` for an agent that read nothing since.
        """
        if agent.role is not Role.OWNER:
            raise PermissionDeniedError(
                "only the owner may read the inboxes of every agent: use list_inbox for yours"
            )
        if status not in ("unread", "all"):
            raise BadRequestError(f"invalid status {status!r}: use unread or all")
        if limit < 1:
            raise BadRequestError("the limit must be at least 1")
        with self._lock:
            kept = [m for m in self.inbox.every_message() if to is None or m.recipient == to]
        agents: dict[str, dict[str, Any]] = {}
        for message in kept:
            line = agents.setdefault(
                message.recipient,
                {
                    "agent": message.recipient,
                    "unread": 0,
                    "oldest_unread_at": None,
                    "last_read_at": None,
                },
            )
            if message.read_at is None:
                line["unread"] += 1
                # Kept oldest first, so the first unread one is the oldest.
                line["oldest_unread_at"] = line["oldest_unread_at"] or message.created_at
            elif line["last_read_at"] is None or _instant(message.read_at) > _instant(
                line["last_read_at"]
            ):
                line["last_read_at"] = message.read_at
        matching = [m for m in kept if status == "all" or not m.is_read]
        shown = matching[:limit]
        return {
            "messages": [message.to_dict() for message in shown],
            "count": len(shown),
            "agents": sorted(agents.values(), key=lambda line: (-line["unread"], line["agent"])),
            "truncated": len(matching) > len(shown),
        }

    def mark_messages_read(
        self, agent: Agent, ids: list[str] | None = None, scope: str | None = None
    ) -> dict[str, Any]:
        """Mark messages sent to ``agent`` as read.

        Without ``ids`` every unread message is marked. An id that is not in the
        agent's inbox is refused, so that a typo is reported.

        With a ``scope`` and no ``ids``, only the messages that session was
        shown are marked. Otherwise a session would mark as read, for every
        other session of the same token, messages it was never shown — the
        message would be lost, and that is the failure the scope exists to
        prevent. Named ids are always marked: asking for one is seeing it.
        """
        with self._lock:
            for message_id in ids or []:
                if not self.inbox.owns(agent.id, message_id):
                    raise NotFoundError(f"no message {message_id!r} in your inbox")
            session = normalize_scope(scope)
            if ids is None and session is not None:
                ids = [
                    message.id
                    for message in self.inbox.for_recipient(agent.id, unread_only=True)
                    if not message.scope or matches_any(session, [message.scope])
                ]
            changed = self.inbox.mark_read(agent.id, ids, self._iso())
            return {
                "marked": [message.id for message in changed],
                "unread": self.inbox.unread_count(agent.id),
            }
