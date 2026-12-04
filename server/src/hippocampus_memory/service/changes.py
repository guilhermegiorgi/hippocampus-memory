"""Reading what changed since the last time an agent looked.

An agent that wants to react to the base — a squad that routes work to the
session that should do it, a board that refreshes — needs the difference, not
the present. Listing the tasks, reading the inbox and searching the notes each
answer the present, and three of them answered one after another are three
races: a task that changes between the first call and the third is seen twice
or not at all.

:meth:`ChangesOperations.list_changes` answers the difference, as one ordered
stream, with a cursor. What it hands back is a short summary of each change,
enough to route it and to decide whether to go and read the thing itself. The
thing itself is read with the operation that owns it: ``read_note`` for a
note, ``list_tasks`` for a task, ``list_inbox`` for a message.

Three choices in here are worth stating, because a reader built on the wrong
assumption loses work rather than reporting an error:

- **The feed is nearly global, and messages are the exception.** A change to
  the base is visible to any token, because the base is: anyone who may read a
  note may know that it changed. A message is not part of the base and only
  its recipient may know it exists, so it appears for the recipient alone —
  not even for the agent that sent it.
- **It is not narrowed by the caller's own project.** The daemon that polls
  this is routing for every session of an identity, and it has a project of
  its own like any other session; narrowing by it would show the daemon only
  its own corner. Narrowing is asked for, with ``scope``, never assumed.
- **A reader that fell behind is told so.** Falling off the end of what is
  kept, or coming back after the feed was lost and made again, is answered
  with the oldest row there is and a flag saying that something was missed —
  never with a quiet resume in the middle, which reads exactly like having
  seen everything.
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import BadRequestError
from ..domain.identity import Agent
from ..rules.scope import matches_any
from ..storage.changes import Change
from .base import ServiceCore


class ChangesOperations(ServiceCore):
    """The ordered feed of what the service accepted, read with a cursor."""

    def list_changes(
        self,
        agent: Agent,
        since: str | None = None,
        limit: int = 100,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Return the changes after ``since``, and the cursor to ask again with.

        ``since`` is a cursor from an earlier answer; it is opaque, and the
        only thing a caller may do with it is send it back. Without one the
        feed starts at the present: a first poll is a reader saying hello, and
        answering it with everything still kept would deliver, as news, work
        that was handled hours ago.

        ``scope`` keeps only the changes of one project. A change that names
        no project is kept as well, as in the listing of tasks: the bias is
        towards showing, because a filter that silently drops work is worse
        than one that shows a little extra.

        The cursor that comes back stands for the last change **looked at**,
        not for the last one returned. A page that held only messages for
        other agents is empty after filtering, and a cursor that stood for the
        last row returned would make such a reader ask for the same page for
        ever.
        """
        self._check_cursor(since)
        wanted = self._check_scope(scope)
        capped = max(1, min(int(limit), self.limits.max_changes))
        # No lock of the base and no rescan: a poll arriving every few seconds
        # must never queue behind a backup push, and the log keeps its own.
        rows, next_cursor, gap = self.changes.since(since, capped)
        visible = [row for row in rows if self._may_see(agent, row, wanted)]
        return {
            "changes": [row.to_dict() for row in visible],
            "count": len(visible),
            "next_cursor": next_cursor,
            "gap": gap,
            "scanned": len(rows),
            "scope": wanted,
        }

    # -- The parts ----------------------------------------------------------------

    @staticmethod
    def _may_see(agent: Agent, change: Change, scope: str | None) -> bool:
        """Tell whether ``agent`` is shown ``change``, under an optional project."""
        if change.kind == "message" and change.to != agent.id:
            return False
        if scope is not None and change.scopes and not matches_any(scope, change.scopes):
            return False
        return True

    def _check_cursor(self, since: str | None) -> None:
        """Refuse a cursor that is not one. A cursor that is merely stale is not refused.

        A malformed cursor is a mistake in the caller and is worth an error. A
        cursor from a feed that was lost, or older than what is kept, is a fact
        about the world: it is answered, with the gap flag raised.
        """
        if since is None:
            return
        epoch, separator, position = str(since).rpartition(".")
        if not separator or not epoch or not position.isdigit():
            raise BadRequestError(
                f"invalid cursor {since!r}: send back the `next_cursor` of an earlier answer,"
                " or leave it out to start from now"
            )
