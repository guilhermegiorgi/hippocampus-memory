"""What was left behind, said to whoever can still act on it.

A base goes stale quietly. A State stops matching the work, a task stays
``doing`` after everybody left it, a message with a decision waits in an inbox
no session opened again. Each of those is visible to an agent that goes and
looks, and nobody goes and looks. So the service says it, in the two places an
agent already reads: the context it asks for before working, and the answer to
each write it makes while working.

Everything here only reads. An item says what is behind and which operation
settles it; settling it is the agent's work, or the owner's decision.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

from ..domain.identity import Agent
from ..domain.layout import UNFINISHED_STATUSES
from ..domain.notes import Note
from ..rules.scope import matches_any, read_scopes
from ..rules.state import Freshness, freshness
from ..rules.tasks import idle_reason, is_unassigned
from .base import ServiceCore, field_of

#: Days a message waits unread before it is pointed out.
MESSAGE_WAIT_DAYS = 2

#: Most items said at once. More than that is a list nobody works through.
MAX_ITEMS = 10

#: Most tasks named by the item about what a decision may change.
_MAX_TASKS = 5


def _item(kind: str, item_id: str, title: str, message: str) -> dict[str, str]:
    return {"kind": kind, "id": item_id, "title": title, "message": message}


def state_message(fresh: Freshness) -> str:
    """Say how far a State is behind, and what settles it."""
    count = f"{fresh.changes} change{'s' if fresh.changes != 1 else ''}"
    if fresh.state is None:
        behind = f"the workstream has no State, and {count} in its entries and tasks"
    else:
        behind = (
            f"the State is of {fresh.state.date} and {count} came after it,"
            f" the last on {(fresh.last_change or '')[:10]}"
        )
    return f"{behind}. Say where the work stands now with update_state"


class AttentionOperations(ServiceCore):
    """Finding what is behind. Every method is called inside the lock."""

    def _curator(self) -> str | None:
        """Return the agent the index names as curator."""
        if not self.base.index_file.is_file():
            return None
        return field_of(self.base.load("index.md"), "curator")

    def _tasks_of(self, workstream_id: str) -> list[Note]:
        """Read the tasks of a workstream, finished ones included."""
        return [
            self.base.load(meta.relative_path)
            for meta in self.index.with_field("task", "workstream", [workstream_id])
        ]

    def _active_workstream(self, note_id: str | None) -> Note | None:
        """Return the workstream with this id, when it is one and is active."""
        meta = self.index.resolve(note_id) if note_id else None
        if meta is None or meta.type != "workstream":
            return None
        return self.base.load(meta.relative_path) if self._is_active(meta.relative_path) else None

    @staticmethod
    def _is_active(relative_path: str) -> bool:
        return "/active/" in f"/{relative_path}"

    def _state_item(self, workstream: Note, tasks: Iterable[Note]) -> dict[str, str] | None:
        """Return the item about the State of a workstream, when it is behind."""
        fresh = freshness(workstream, tasks, self._curator())
        if not fresh.behind:
            return None
        return _item("state-behind", workstream.id, workstream.title, state_message(fresh))

    def _task_items(self, tasks: Iterable[Note]) -> list[dict[str, str]]:
        """Return one item for each task that stopped, the longest stopped first."""
        today = self._now().date()
        stopped = []
        for task in tasks:
            reason = idle_reason(task, today)
            if reason is not None:
                stopped.append((field_of(task, "updated") or "", task, reason))
        stopped.sort(key=lambda row: (row[0], row[1].id))
        return [
            _item(
                "task-idle",
                task.id,
                task.title,
                f"{reason}. Record what happened with update_task, finish it, or drop it"
                " with a note saying why",
            )
            for _, task, reason in stopped
        ]

    # -- While working ------------------------------------------------------------

    def _follow_up(self, *workstreams: str | None) -> list[dict[str, str]]:
        """Return what a write just left behind in the workstreams it touched."""
        items = []
        for workstream_id in dict.fromkeys(workstreams):
            workstream = self._active_workstream(workstream_id)
            if workstream is not None:
                item = self._state_item(workstream, self._tasks_of(workstream.id))
                if item is not None:
                    items.append(item)
        return items[:MAX_ITEMS]

    def _follow_up_of(self, note: Note) -> list[dict[str, str]]:
        """Return what a write on ``note`` leaves to be done.

        That is the State of the workstream the note is or belongs to and, on a
        decision, the tasks it may change.
        """
        items = self._follow_up(
            note.id if note.type == "workstream" else field_of(note, "workstream")
        )
        if note.type == "decision":
            items = self._touched_by_decision(note) + items
        return items[:MAX_ITEMS]

    def _touched_by_decision(self, decision: Note) -> list[dict[str, str]]:
        """Return the unfinished tasks a decision may change.

        A decision that cancels or replaces something is worth little while
        the tasks it changes still say the opposite. The tasks it links to, and
        those of the workstreams it links to or belongs to, are named, for the
        agent to say which ones change.
        """
        linked = [*decision.links(), field_of(decision, "workstream") or ""]
        items = []
        direct: list[Note] = []
        for target in dict.fromkeys(linked):
            meta = self.index.resolve(target) if target else None
            if meta is None:
                continue
            if meta.type == "task":
                direct.append(self.base.load(meta.relative_path))
            elif meta.type == "workstream":
                items.append((meta.id, meta.title, self._tasks_of(meta.id)))
        if direct:
            items.insert(0, (decision.id, decision.title, direct))
        found = []
        for item_id, title, tasks in items:
            open_ids = sorted(task.id for task in tasks if task.status in UNFINISHED_STATUSES)
            if open_ids:
                more = len(open_ids) - _MAX_TASKS
                names = ", ".join(open_ids[:_MAX_TASKS]) + (f" and {more} more" if more > 0 else "")
                found.append(
                    _item(
                        "tasks-to-check",
                        item_id,
                        title,
                        f"unfinished tasks this decision may change: {names}. Update, finish or"
                        " drop the ones it does, and move the State with update_state",
                    )
                )
        return found[:MAX_ITEMS]

    # -- Before working -----------------------------------------------------------

    def _workstreams_of(self, session: str, tasks: list[Note]) -> list[Note]:
        """Return the active workstreams of a project.

        A workstream says its projects in ``repos``, and few do. The tasks say
        the rest: a workstream with unfinished tasks of this project is one the
        project moves, and failing any, one that ever had them.
        """
        active = [
            self.base.load(meta.relative_path)
            for meta in self.index.all("workstream")
            if self._is_active(meta.relative_path)
        ]
        own = [task for task in tasks if matches_any(session, read_scopes(_scope_of(task)))]
        moving = {field_of(t, "workstream") for t in own if t.status in UNFINISHED_STATUSES}
        found = [
            note
            for note in active
            if note.id in moving or matches_any(session, read_scopes(note.frontmatter.get("repos")))
        ]
        if found:
            return found
        ever = {field_of(task, "workstream") for task in own}
        return [note for note in active if note.id in ever]

    def _attention(
        self,
        agent: Agent,
        session: str | None,
        here: list[Note],
        elsewhere: list[Note],
        tasks: list[Note],
    ) -> dict[str, Any]:
        """Return what waits for ``agent`` in its project, and a count of the other ones.

        ``here`` and ``elsewhere`` are its unfinished tasks, already split by
        project, and ``tasks`` every task of the base. The other projects come
        as counts: they belong to other sessions, but a project no session
        opens has nobody else to say that something waits there.
        """
        items: list[dict[str, str]] = []
        named = {field_of(task, "workstream") for task in tasks}
        repos = {owner: self.repos_of_workstream(owner) for owner in named if owner}
        if session is not None:
            workstreams = self._workstreams_of(session, tasks)
            for workstream in workstreams:
                item = self._state_item(
                    workstream,
                    [task for task in tasks if field_of(task, "workstream") == workstream.id],
                )
                if item is not None:
                    items.append(item)
            loose = [
                task
                for task in tasks
                if task.status in UNFINISHED_STATUSES
                and not field_of(task, "workstream")
                and matches_any(session, read_scopes(_scope_of(task)))
            ]
            if loose and not workstreams:
                items.append(
                    _item(
                        "no-workstream",
                        session,
                        session.rsplit("/", 1)[-1],
                        f"{len(loose)} unfinished task{'s' if len(loose) != 1 else ''} of this"
                        " project and no workstream, so nothing says where the project stands."
                        " Find its workstream, or create one with write_note, and put the tasks"
                        " in it with update_task(workstream=...)",
                    )
                )

        limit = self._now() - dt.timedelta(days=MESSAGE_WAIT_DAYS)
        waiting = [
            message
            for message in self.inbox.for_recipient(agent.id, unread_only=True)
            if dt.datetime.fromisoformat(message.created_at) <= limit
        ]
        others: dict[str, dict[str, Any]] = {}

        def other(scope: str) -> dict[str, Any]:
            return others.setdefault(
                scope,
                {
                    "scope": scope,
                    "idle_tasks": 0,
                    "unread_messages": 0,
                    "oldest_unread_at": None,
                },
            )

        mine = []
        for message in waiting:
            if session is not None and message.scope and not matches_any(session, [message.scope]):
                line = other(message.scope)
                line["unread_messages"] += 1
                # The inbox is oldest first, so the first one seen is the oldest.
                line["oldest_unread_at"] = line["oldest_unread_at"] or message.created_at
            else:
                mine.append(message)
        if mine:
            items.append(
                _item(
                    "messages-unread",
                    "inbox",
                    f"{len(mine)} unread message{'s' if len(mine) != 1 else ''}",
                    f"unread for over {MESSAGE_WAIT_DAYS} days, the oldest from"
                    f" {mine[0].sender} on {mine[0].created_at[:10]}. Read them with list_inbox."
                    " For each one about your work, record in the base what it decides and"
                    " mark it as read by its id; tell the owner about the others, which name"
                    " no project",
                )
            )
        # A task nobody holds is nobody's to be reminded of, so whoever works on
        # the project is told about it.
        nobodys = [
            task
            for task in tasks
            if session is not None
            and task.status in UNFINISHED_STATUSES
            and is_unassigned(task)
            and matches_any(session, self.scopes_of_task(task, repos))
        ]
        items += self._task_items([*here, *nobodys])

        today = self._now().date()
        for task in elsewhere:
            if idle_reason(task, today) is None:
                continue
            scopes = self.scopes_of_task(task, repos)
            if scopes:
                other(scopes[0])["idle_tasks"] += 1
        return {
            "items": items[:MAX_ITEMS],
            "count": len(items),
            "elsewhere": sorted(
                others.values(),
                key=lambda line: (-line["unread_messages"] - line["idle_tasks"], line["scope"]),
            ),
        }


def _scope_of(task: Note) -> Any:
    return task.frontmatter.get("scope")
