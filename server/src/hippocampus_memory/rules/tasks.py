"""Tasks: who may change one, and what a change has to say.

A task is a note of type ``task``. Its ``status`` and its ``assignee`` are what
a dashboard reads and what an agent acts on, so they change only through the
task operations, which apply the rules written here.

The rules keep two things true. The agent a task is assigned to is the one that
says where the task stands: nobody else closes it or moves it on, except the
owner and the curator. And a task is never closed, dropped or blocked without a
dated note saying why, so that the history of the task explains itself.
"""

from __future__ import annotations

import datetime as dt

from ..domain.identity import Agent, Role
from ..domain.notes import Note
from ..domain.timeutil import is_date

#: Statuses a task takes only together with a note that says why.
NOTE_REQUIRED_STATUSES = ("blocked", "done", "dropped")

#: Days without a change after which an unfinished task has stopped. A task
#: being done is expected to move; one that waits may wait longer.
IDLE_DAYS = {"doing": 3, "open": 7, "blocked": 7}


def assignee_of(task: Note) -> str | None:
    """Return the id of the agent a task is assigned to, or ``None``."""
    value = task.frontmatter.get("assignee")
    return str(value).strip() if value not in (None, "") else None


def is_unassigned(task: Note) -> bool:
    """Tell whether nobody holds the task, which means anyone may take it."""
    return assignee_of(task) is None


def may_change(agent: Agent, task: Note) -> bool:
    """Tell whether ``agent`` may change ``task``.

    The agent a task is assigned to may change it, and so may the owner and the
    curator. A task assigned to nobody may be changed by anyone, since taking
    it is itself a change.
    """
    if agent.role in (Role.OWNER, Role.CURATOR) or is_unassigned(task):
        return True
    return assignee_of(task) == agent.id


def may_finish(agent: Agent, task: Note) -> bool:
    """Tell whether ``agent`` may mark ``task`` as done or as dropped.

    That is the word of the agent the task is assigned to, or of the owner and
    the curator. A task assigned to nobody is closed only by the owner or the
    curator: an agent that did the work without taking the task asks them to.
    """
    if agent.role in (Role.OWNER, Role.CURATOR):
        return True
    return not is_unassigned(task) and assignee_of(task) == agent.id


def idle_reason(task: Note, today: dt.date) -> str | None:
    """Say why an unfinished task looks abandoned, or ``None`` when it does not.

    A task past its due date is late whatever its last change says. A task set
    aside until a later day is waiting on purpose, and is left alone until then.
    """
    limit = IDLE_DAYS.get(task.status)
    if limit is None:
        return None
    deferred = str(task.frontmatter.get("defer_until") or "").strip()
    if is_date(deferred) and deferred > today.isoformat():
        return None
    due = str(task.frontmatter.get("due") or "").strip()
    if is_date(due) and due < today.isoformat():
        return f"{task.status} and due on {due}"
    changed = str(task.frontmatter.get("updated") or task.frontmatter.get("opened") or "")[:10]
    if not is_date(changed):
        return None
    days = (today - dt.date.fromisoformat(changed)).days
    if days < limit:
        return None
    return f"{task.status} and without a change since {changed}, {days} days ago"
