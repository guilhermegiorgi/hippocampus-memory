"""The operations on tasks.

A task is a note of type ``task``, kept in ``workstreams/tasks/``. Its status
is in its frontmatter alone, because a task changes status many times and a
file that moved each time would make the history of the base harder to read.

The operations give tasks a shape a dashboard can rely on. ``list_tasks`` answers
questions such as "what is open and who holds it"; ``create_task``,
``update_task`` and ``handoff_task`` are the only way to change the status, the
assignee and the persona, so those fields always mean what they say. Every
change is a dated entry on the task, signed by the agent that made it, and the
task keeps the whole history of who did what with it.

"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

from ..domain.errors import (
    BadRequestError,
    ConflictError,
    PermissionDeniedError,
)
from ..domain.identity import Agent
from ..domain.layout import (
    FINISHED_STATUSES,
    TASK_STATUSES,
    UNFINISHED_STATUSES,
    is_valid_id,
)
from ..domain.notes import Note
from ..domain.timeutil import is_date, timestamp
from ..rules import tasks as task_rules
from ..rules.auth import Role
from ..rules.scope import matches_any, normalize_scope, read_scopes
from ..rules.signature import sign
from ..rules.state import freshness
from ..rules.validation import validate_note, validate_text
from ..storage.search import NoteMeta
from .attention import AttentionOperations
from .base import field_of

#: Statuses that end a task.
_FINISHED = frozenset(FINISHED_STATUSES)

#: Most tasks of a workstream shown in the context of a task.
_CONTEXT_TASKS = 10

#: Fields of a task that only the task operations change.
_MANAGED_FIELDS = ("status", "assignee", "persona", "opened", "closed", "updated")

_RESERVED_FIELDS = ("id", "type", "aliases", "author")


#: A frontmatter field as text. It lives in :mod:`.base`, where the resolving
#: of a task's projects needs it too.
_field = field_of


class TaskOperations(AttentionOperations):
    """The operations that read and change tasks."""

    # -- Reading ----------------------------------------------------------------

    def list_tasks(
        self,
        status: str | None = None,
        assignee: str | None = None,
        workstream: str | None = None,
        limit: int | None = None,
        persona: str | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Return the tasks that match the given filters.

        ``status`` is one status, several separated by commas, or ``all``. By
        default only the tasks that are not finished are returned. ``assignee``,
        ``workstream`` and ``persona`` are exact matches, on an agent id, on a
        workstream id and on the persona a task declares. The tasks come with
        the field values a dashboard shows, most recently changed first.

        ``scope`` is the project the caller is working on. With one, ``tasks``
        holds the tasks of that project and those that name no project, and
        ``other_scopes`` holds the rest, which belong to the same agents in
        another project. They are set apart, never dropped.
        """
        statuses = self._statuses(status)
        cap = max(1, min(int(limit or self.limits.max_tasks), self.limits.max_tasks))
        wanted_persona = persona.strip() if persona else ""
        with self._lock:
            self._sync()
            metas = self.index.with_field("task", "status", statuses)
            tasks = [self.base.load(meta.relative_path) for meta in metas]
            if assignee:
                tasks = [task for task in tasks if _field(task, "assignee") == assignee]
            if workstream:
                tasks = [task for task in tasks if _field(task, "workstream") == workstream]
            if wanted_persona:
                tasks = [task for task in tasks if task.persona == wanted_persona]
            tasks.sort(key=lambda task: task.id)
            tasks.sort(key=lambda task: _field(task, "updated") or "", reverse=True)
            elsewhere: list[Note] = []
            session = normalize_scope(scope)
            if session is not None:
                here, elsewhere = self._split_by_scope(tasks, session)
                tasks = here
            truncated = len(tasks) > cap
            tasks = tasks[:cap]
            workstreams: dict[str, Any] = {}
            for task in tasks:
                owner = _field(task, "workstream")
                if owner and owner not in workstreams:
                    meta = self.index.resolve(owner)
                    if meta is not None:
                        workstreams[owner] = dict(
                            self._summary(meta), status=self.base.load(meta.relative_path).status
                        )
            listed = {
                "tasks": [self._task_dict(task) for task in tasks],
                "count": len(tasks),
                "truncated": truncated,
                "workstreams": workstreams,
            }
            if session is not None:
                listed["scope"] = session
                listed["other_scopes"] = [
                    self._task_dict(task) for task in elsewhere[: self.limits.max_tasks]
                ]
            return listed

    # -- Writing ----------------------------------------------------------------

    def create_task(
        self,
        agent: Agent,
        task_id: str,
        title: str,
        body: str = "",
        done_when: str | None = None,
        workstream: str | None = None,
        assignee: str | None = None,
        due: str | None = None,
        persona: str | None = None,
        scope: str | None = None,
        session_scope: str | None = None,
        defer_until: str | None = None,
    ) -> dict[str, Any]:
        """Create a task and return it. Every role may create a task.

        The title is the heading of the note. ``body`` says what the task is,
        for whom and why; ``done_when`` says how one tells it is finished.
        ``workstream`` is the id of the workstream the task belongs to, when
        there is one. ``persona`` is the function the task is declared under,
        which the agent gives and the service does not check.

        Three things can say which project a task belongs to, and they are
        read in this order. ``scope`` is what the caller stated, and it always
        wins. Failing that, the task takes the ``repos`` of its workstream, so
        that work assigned by an agent that knows no paths still reaches the
        right session. ``session_scope``, the project the caller happens to be
        working in, is only the last resort: where an agent is sitting is weak
        evidence next to what a workstream declares about itself, and letting
        it win would address a task to whoever typed it rather than to whoever
        the work belongs to. A new task is
        ``open``.

        ``defer_until`` is the day the task comes back into view: until then it
        stays open but is not waiting on anyone, so a dashboard may set it
        aside. It cannot be a day already gone.
        """
        title = " ".join((title or "").split())
        if not title:
            raise BadRequestError("a task needs a title")
        if not is_valid_id(task_id):
            raise BadRequestError(
                f"invalid task id {task_id!r}: use lowercase letters, digits and hyphens,"
                " start and end with a letter or a digit"
            )
        text = self._task_body(title, body, done_when)
        persona_name = self._check_persona(persona)
        with self._lock:
            self._sync()
            if self.index.resolve(task_id) is not None:
                raise ConflictError(f"a note with the id {task_id!r} already exists")
            workstream_id = self._check_workstream(workstream)
            assignee_id = self._check_assignee(assignee, agent)
            due_date = self._check_due(due)
            now = self._now()
            deferred = self._check_defer(defer_until, now)
            fields: dict[str, Any] = {
                "status": "open",
                "opened": now.date().isoformat(),
                "opened_at": timestamp(now),
                "updated": timestamp(now),
            }
            if workstream_id:
                fields["workstream"] = workstream_id
            if assignee_id:
                fields["assignee"] = assignee_id
            if due_date:
                fields["due"] = due_date
            if deferred:
                fields["defer_until"] = deferred
            if persona_name:
                fields["persona"] = persona_name
            declared = self._check_scope(scope) or self._inherited_scope(session_scope, workstream)
            if declared:
                fields["scope"] = declared
            self._reject(
                validate_note(
                    note_id=task_id,
                    note_type="task",
                    body=text,
                    aliases=[],
                    fields=fields,
                    layout=self.base.layout,
                    known_ids=self._known_ids(),
                    max_bytes=self.limits.max_note_bytes,
                )
            )
            result = self._write_note_file(
                note_id=task_id,
                note_type="task",
                body=text,
                aliases=[],
                fields=fields,
                agent=agent,
                existing=None,
                message=f"create_task: {task_id}",
                change=self._task_change(task_id, fields, f"created: {title}"),
            )
            return {
                "task": self._task_dict(result["note"]),
                "commit": result["commit"],
                "follow_up": self._follow_up_of(result["note"]),
            }

    def update_task(
        self,
        agent: Agent,
        task_id: str,
        status: str | None = None,
        assignee: str | None = None,
        due: str | None = None,
        note: str | None = None,
        persona: str | None = None,
        scope: str | None = None,
        defer_until: str | None = None,
        triaged: str | None = None,
        closed: str | None = None,
        workstream: str | None = None,
    ) -> dict[str, Any]:
        """Change the status, assignee, due date, persona or project of a task, or add a note.

        The agent a task is assigned to may change it; so may the owner and the
        curator. Taking a task that nobody holds needs only ``status="doing"``:
        it is then assigned to the caller. A task is marked ``blocked``,
        ``done`` or ``dropped`` only with a ``note`` that says why, and only its
        assignee, the owner or the curator may finish it. ``assignee``, ``due``,
        ``persona``, ``scope`` or ``defer_until`` given as an empty text removes the
        value. Every change is one dated entry on the task.

        ``defer_until`` sets a task aside until a day that has not passed. A task
        that is finished is no longer deferred: the field goes with it, since a
        date on a closed task would only bring it back into view by mistake.

        ``triaged`` records the day a finished task was reviewed for triage, so
        the ``task-triage`` lint stops pointing at it. It is refused on a task
        that is not done, and on a day still to come; reopening the task and
        closing it again brings the warning back, since the triage was of the
        task as it was then.

        ``closed`` is the day a task was finished. It is set when the status
        moves to ``done`` or ``dropped`` and kept as it is by every other change,
        so a note or a triage on a finished task never moves it. Giving it
        corrects that day: only the owner and the curator may, only on a
        finished task, with a note saying why, and never to a day before the
        task was opened or still to come.

        ``scope`` is the project the task belongs to. It is the only way to
        address a task that already exists, since the project it inherits from
        its workstream is written on the workstream, not on the task. It is
        changed by whoever may change the rest of the task, and by no one else.
        Sessions that share a token are one agent, so one of them can re-address
        the work of another: what protects them from each other is that the
        value is never taken from the session's header, only from the call, and
        that the change is written on the task as a dated entry.

        ``workstream`` puts the task in a workstream, or takes it out with an
        empty text. A task that names no project of its own then follows the
        projects of that workstream.
        """
        note_text = (note or "").strip()
        with self._lock:
            self._sync()
            task = self._task(task_id)
            if not task_rules.may_change(agent, task):
                raise PermissionDeniedError(
                    f"a {agent.role.value} may change only a task assigned to it;"
                    f" {task_id!r} is assigned to {task_rules.assignee_of(task)!r}"
                )
            now = self._now()
            changes: list[str] = []
            fields: dict[str, Any] = {
                key: value for key, value in task.frontmatter.items() if key not in _RESERVED_FIELDS
            }

            new_status = task.status
            if status is not None and status != task.status:
                new_status = self._statuses(status)[0]
                if new_status in _FINISHED and not task_rules.may_finish(agent, task):
                    raise PermissionDeniedError(
                        f"a {agent.role.value} may mark as finished only a task assigned to it;"
                        f" {task_id!r} is assigned to {task_rules.assignee_of(task)!r}"
                    )
                if new_status in task_rules.NOTE_REQUIRED_STATUSES and not note_text:
                    raise BadRequestError(
                        f"a task is not marked {new_status!r} without a note saying why;"
                        " give one as the note"
                    )
                changes.append(f"status: {task.status} → {new_status}")
            fields["status"] = new_status
            old_closed = _field(task, "closed")
            if new_status not in _FINISHED:
                new_closed = None
            elif new_status != task.status or not old_closed:
                # The task finishes now, or moves from one finished status to
                # the other: that is the day it closed.
                new_closed = now.date().isoformat()
            else:
                # Nothing about its end changed: a note or a triage on a
                # finished task must not move the day it was finished.
                new_closed = old_closed
            if closed is not None:
                new_closed = self._check_closed(agent, task, closed, new_status, note_text, now)
                if new_closed != old_closed:
                    changes.append(f"closed: {old_closed or 'none'} → {new_closed}")
            fields["closed"] = new_closed

            new_assignee = task_rules.assignee_of(task)
            if assignee is not None:
                new_assignee = self._check_assignee(assignee, agent)
                if new_assignee != task_rules.assignee_of(task):
                    changes.append(
                        f"assignee: {task_rules.assignee_of(task) or 'nobody'}"
                        f" → {new_assignee or 'nobody'}"
                    )
            if new_status == "doing" and new_assignee is None:
                # Taking a task that nobody holds assigns it to the taker.
                new_assignee = agent.id
                changes.append(f"assignee: nobody → {agent.id}")
            fields["assignee"] = new_assignee

            new_due = _field(task, "due")
            if due is not None:
                new_due = self._check_due(due)
                if new_due != _field(task, "due"):
                    changes.append(f"due: {_field(task, 'due') or 'none'} → {new_due or 'none'}")
            fields["due"] = new_due

            old_defer = _field(task, "defer_until")
            new_defer = old_defer
            if defer_until is not None:
                new_defer = self._check_defer(defer_until, now)
            if new_status in _FINISHED:
                new_defer = None
            if new_defer != old_defer:
                changes.append(f"defer_until: {old_defer or 'none'} → {new_defer or 'none'}")
            fields["defer_until"] = new_defer

            new_persona = task.persona or None
            if persona is not None:
                new_persona = self._check_persona(persona)
                if new_persona != (task.persona or None):
                    changes.append(f"persona: {task.persona or 'none'} → {new_persona or 'none'}")
            fields["persona"] = new_persona

            old_triaged = _field(task, "triaged")
            new_triaged = old_triaged
            if triaged is not None:
                new_triaged = self._check_triaged(triaged, new_status, now)
                if new_triaged != old_triaged:
                    changes.append(f"triaged: {old_triaged or 'none'} → {new_triaged or 'none'}")
            fields["triaged"] = new_triaged

            if scope is not None:
                # Only when the call says so: `fields` carries the frontmatter
                # as it was written, and a scope set by hand may be a list,
                # which reading it as text would flatten into nonsense.
                new_scope = self._check_scope(scope)
                if new_scope != _field(task, "scope"):
                    changes.append(
                        f"scope: {_field(task, 'scope') or 'none'} → {new_scope or 'none'}"
                    )
                fields["scope"] = new_scope

            if workstream is not None:
                new_workstream = self._check_workstream(workstream)
                if new_workstream != _field(task, "workstream"):
                    changes.append(
                        f"workstream: {_field(task, 'workstream') or 'none'}"
                        f" → {new_workstream or 'none'}"
                    )
                fields["workstream"] = new_workstream

            if not changes and not note_text:
                raise BadRequestError(
                    "nothing to change: give a status, an assignee, a due date, a deferral,"
                    " a persona, a project, a workstream, a triage day or a note"
                )
            entry_text = "; ".join(changes) + (f" — {note_text}" if note_text else "")
            self._reject(validate_text(entry_text, self._known_ids(), self.limits.max_entry_bytes))
            fields["updated"] = timestamp(now)
            entry = f"- {timestamp(now)} {entry_text} ({sign(agent)})"
            result = self._write_note_file(
                note_id=task.id,
                note_type="task",
                body=self._with_entry(task, entry),
                aliases=task.aliases,
                fields=fields,
                agent=agent,
                existing=task,
                message=f"update_task: {task.id}",
                change=self._task_change(task.id, fields, entry_text),
            )
            return {
                "task": self._task_dict(result["note"]),
                "commit": result["commit"],
                "entry": entry,
                "follow_up": self._follow_up_of(result["note"]),
            }

    def handoff_task(
        self,
        agent: Agent,
        task_id: str,
        to: str,
        done: str,
        next: str,
        blocked: str | None = None,
    ) -> dict[str, Any]:
        """Hand a task over to another agent.

        The handoff says what was done, what comes next and, when there is one,
        what blocks the task. It is written on the task as a dated entry, and
        the task becomes ``open`` in the hands of the other agent. That entry is
        what the next agent reads first, so it has what the session handoff has,
        for one task. Only the agent holding the task, the owner or the curator
        may hand it over.
        """
        done_text, next_text = done.strip(), next.strip()
        blocked_text = (blocked or "").strip()
        if not done_text or not next_text:
            raise BadRequestError("a handoff says what was done and what comes next")
        with self._lock:
            self._sync()
            task = self._task(task_id)
            if not task_rules.may_change(agent, task):
                raise PermissionDeniedError(
                    f"a {agent.role.value} may hand over only a task assigned to it;"
                    f" {task_id!r} is assigned to {task_rules.assignee_of(task)!r}"
                )
            to_id = self._check_assignee(to, agent)
            if to_id == agent.id:
                raise BadRequestError(
                    "a task is not handed over to the agent that holds it;"
                    " to record progress, use update_task with a note"
                )
            now = self._now()
            stamp = timestamp(now)
            lines = [f"- {stamp} handoff: {agent.id} → {to_id} ({sign(agent)})"]
            for label, text in (
                ("Done", done_text),
                ("Next", next_text),
                ("Blocked", blocked_text),
            ):
                if text:
                    lines.append(f"  - {label}: {text}")
            entry = "\n".join(lines)
            self._reject(
                validate_text("\n".join(lines[1:]), self._known_ids(), self.limits.max_entry_bytes)
            )
            fields: dict[str, Any] = {
                key: value for key, value in task.frontmatter.items() if key not in _RESERVED_FIELDS
            }
            fields.update(status="open", assignee=to_id, closed=None, updated=stamp)
            result = self._write_note_file(
                note_id=task.id,
                note_type="task",
                body=self._with_entry(task, entry),
                aliases=task.aliases,
                fields=fields,
                agent=agent,
                existing=task,
                message=f"handoff_task: {task.id} to {to_id}",
                change=self._task_change(
                    task.id, fields, f"handed over from {agent.id} to {to_id}"
                ),
            )
            return {
                "task": self._task_dict(result["note"]),
                "handoff": {
                    "from": agent.id,
                    "to": to_id,
                    "at": stamp,
                    "done": done_text,
                    "next": next_text,
                    "blocked": blocked_text or None,
                },
                "commit": result["commit"],
                "follow_up": self._follow_up_of(result["note"]),
            }

    def guard_task_note(
        self, note_type: str, fields: Mapping[str, Any], existing: Note | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Keep ``write_note`` from creating a task or changing what the task operations own.

        Returns the fields to write and the issues found. A task is created with
        :meth:`create_task`; its status, its assignee and its dates change with
        the task operations. Replacing the text of a task keeps those fields as
        they are.
        """
        issues: list[dict[str, Any]] = []
        allowed: dict[str, Any] = {}
        for key, value in fields.items():
            if key in _MANAGED_FIELDS:
                if existing is None or existing.type != "task":
                    issues.append(
                        {
                            "code": "task-operation",
                            "message": f"the field {key!r} of a task changes only through the"
                            " task operations (create_task, update_task, handoff_task)",
                        }
                    )
                elif value != existing.frontmatter.get(key):
                    issues.append(
                        {
                            "code": "task-operation",
                            "message": f"the field {key!r} of a task changes only through the"
                            " task operations (update_task, handoff_task);"
                            " send the task's own value to keep it, or leave the field out",
                        }
                    )
            else:
                allowed[key] = value
        if existing is not None and existing.type == "task":
            for key in _MANAGED_FIELDS:
                if key in existing.frontmatter:
                    allowed[key] = existing.frontmatter[key]
        return allowed, issues

    # -- Inside -----------------------------------------------------------------

    @staticmethod
    def _with_entry(task: Note, entry: str) -> str:
        """Return the text of a task with one more dated entry at its end."""
        # The first entry is separated from the text above it by a blank line.
        separator = "\n" if "\n- " in task.body else "\n\n"
        return task.body.rstrip("\n") + separator + entry + "\n"

    def _task(self, task_id: str) -> Note:
        """Read the task with the given id. Call inside the lock."""
        note = self._load(task_id)
        if note.type != "task":
            raise BadRequestError(f"the note {task_id!r} is a {note.type or 'note'}, not a task")
        return note

    def _tasks(self) -> list[Note]:
        """Read every task of the base. Call inside the lock."""
        return [self.base.load(meta.relative_path) for meta in self.index.all("task")]

    def _inherited_scope(self, session_scope: str | None, workstream: str | None) -> str | None:
        """Return the caller's own project, but only when nothing better says otherwise.

        A workstream that declares ``repos`` has already said where its work
        belongs, and it knows better than the window the task was typed in.
        Taking the caller's project here would stamp the task with the wrong
        one and send it to the wrong session — the very failure the scope was
        added to prevent, arriving by another road.
        """
        declared = self._check_scope(session_scope)
        if declared is None:
            return None
        if workstream:
            meta = self.index.resolve(workstream)
            if meta is not None and read_scopes(
                self.base.load(meta.relative_path).frontmatter.get("repos")
            ):
                return None
        return declared

    def _task_change(self, task_id: str, fields: Mapping[str, Any], title: str) -> dict[str, Any]:
        """Describe, for the feed, a task that was created or changed.

        It is built from the fields about to be written, not from the task as
        it was, so a reader routing by project or by assignee acts on the new
        state and not on the one the change just replaced.
        """
        own = read_scopes(fields.get("scope"))
        workstream = str(fields.get("workstream") or "").strip() or None
        assignee = str(fields.get("assignee") or "").strip() or None
        persona = str(fields.get("persona") or "").strip() or None
        return {
            "kind": "task",
            "changed_id": task_id,
            "title": title,
            "to": assignee,
            "task": task_id,
            "scopes": own or self.repos_of_workstream(workstream),
            "persona": persona,
            "workstream": workstream,
        }

    def _repos_by_workstream(self, tasks: list[Note]) -> dict[str, list[str]]:
        """Read the ``repos`` of every workstream the tasks name, once each."""
        repos: dict[str, list[str]] = {}
        for task in tasks:
            owner = _field(task, "workstream")
            if not owner or owner in repos:
                continue
            meta = self.index.resolve(owner)
            repos[owner] = (
                read_scopes(self.base.load(meta.relative_path).frontmatter.get("repos"))
                if meta is not None
                else []
            )
        return repos

    def _split_by_scope(self, tasks: list[Note], session: str) -> tuple[list[Note], list[Note]]:
        """Split tasks into those of ``session`` and those of another project.

        A task with no project of its own stays in the first group: it was
        never addressed, so it is for whoever picks it up.
        """
        repos = self._repos_by_workstream(tasks)
        here: list[Note] = []
        elsewhere: list[Note] = []
        for task in tasks:
            declared = self.scopes_of_task(task, repos)
            if not declared or matches_any(session, declared):
                here.append(task)
            else:
                elsewhere.append(task)
        return here, elsewhere

    def _task_dict(self, note: Note) -> dict[str, Any]:
        """Return a task with the fields a dashboard reads."""
        return {
            "id": note.id,
            "type": "task",
            "title": note.title,
            "path": note.relative_path,
            "author": note.author,
            "status": note.status,
            "assignee": _field(note, "assignee"),
            "persona": _field(note, "persona"),
            "workstream": _field(note, "workstream"),
            "scope": _field(note, "scope"),
            "due": _field(note, "due"),
            "defer_until": _field(note, "defer_until"),
            "opened": _field(note, "opened"),
            "opened_at": _field(note, "opened_at"),
            "closed": _field(note, "closed"),
            "triaged": _field(note, "triaged"),
            "updated": _field(note, "updated"),
        }

    def _unfinished(self, tasks: list[Note]) -> list[Note]:
        return [task for task in tasks if task.status in UNFINISHED_STATUSES]

    def workstream_summary(
        self, meta: NoteMeta, tasks: list[Note], curator: str | None = None
    ) -> dict[str, Any]:
        """Return a workstream with its unfinished tasks and how current its State is."""
        own = [task for task in tasks if _field(task, "workstream") == meta.id]
        fresh = freshness(self.base.load(meta.relative_path), own, curator)
        return dict(
            self._summary(meta),
            open_tasks=len(self._unfinished(own)),
            state_date=fresh.state.date if fresh.state else None,
            changes_since_state=fresh.changes,
            state_behind=fresh.behind,
        )

    def task_context(self, query: str, tasks: list[Note]) -> dict[str, Any]:
        """Return what an agent needs about a task or a workstream. Call inside the lock.

        When ``query`` is the id of a task or of a workstream, that note is the
        centre. Otherwise the workstream whose text best matches the query is.
        The open tasks of that workstream come along.
        """
        meta = self.index.resolve(query)
        task_note = self.base.load(meta.relative_path) if meta and meta.type == "task" else None
        workstream: Note | None = None
        if meta and meta.type == "workstream":
            workstream = self.base.load(meta.relative_path)
        else:
            owner = _field(task_note, "workstream") if task_note else None
            owner_meta = self.index.resolve(owner) if owner else None
            if owner_meta is not None:
                workstream = self.base.load(owner_meta.relative_path)
            else:
                hits = self.index.search(query, "workstream", limit=1)
                workstream = self.base.load(hits[0]["path"]) if hits else None
        related: list[dict[str, str]] = []
        seen: set[str] = set()
        for source in (workstream, task_note):
            for target in source.links() if source else ():
                linked = self.index.resolve(target)
                if linked is not None and linked.id not in seen:
                    seen.add(linked.id)
                    related.append(self._summary(linked))
        open_tasks = (
            [
                task
                for task in self._unfinished(tasks)
                if _field(task, "workstream") == workstream.id
            ]
            if workstream
            else []
        )
        return {
            "query": query,
            "workstream": workstream.to_dict() if workstream else None,
            "task": task_note.to_dict() if task_note else None,
            "related": related,
            "open_tasks": [self._task_dict(task) for task in open_tasks[:_CONTEXT_TASKS]],
        }

    def _statuses(self, status: str | None) -> list[str]:
        """Turn the ``status`` argument into a list of statuses."""
        if status is None:
            return list(UNFINISHED_STATUSES)
        words = [word.strip() for word in status.split(",") if word.strip()]
        if words == ["all"]:
            return list(TASK_STATUSES)
        unknown = [word for word in words if word not in TASK_STATUSES]
        if unknown or not words:
            raise BadRequestError(
                f"unknown status {', '.join(unknown)!r}. Statuses are:"
                f" {', '.join(TASK_STATUSES)}, or all"
            )
        return words

    def _known_agent_ids(self, agent: Agent) -> frozenset[str]:
        """Return the ids an agent may give to an assignee. Call inside the lock."""
        known = {declared.id for declared in self.declared_agents}
        known.update(record.id for record in self.agents.all() if record.is_active)
        # The agent making the call may always assign a task to itself.
        known.add(agent.id)
        return frozenset(known)

    def _check_assignee(self, value: str | None, agent: Agent) -> str | None:
        """Return the id of a valid assignee, or ``None`` for none. Call inside the lock."""
        if value is None or not str(value).strip():
            return None
        assignee = str(value).strip()
        if assignee not in self._known_agent_ids(agent):
            known = ", ".join(sorted(self._known_agent_ids(agent)))
            raise BadRequestError(
                f"unknown agent {assignee!r} as assignee. Agents that may use this base: {known}"
            )
        return assignee

    def _check_workstream(self, value: str | None) -> str | None:
        """Return the id of an existing workstream, or ``None``. Call inside the lock."""
        if value is None or not str(value).strip():
            return None
        workstream = str(value).strip()
        meta = self.index.resolve(workstream)
        if meta is None or meta.type != "workstream":
            raise BadRequestError(
                f"the workstream {workstream!r} does not exist; create the workstream first"
            )
        return workstream

    @staticmethod
    def _check_due(value: str | None) -> str | None:
        """Return a valid due date, or ``None`` for none."""
        if value is None or not str(value).strip():
            return None
        due = str(value).strip()
        if not is_date(due):
            raise BadRequestError(f"invalid due date {value!r}: use YYYY-MM-DD")
        return due

    @staticmethod
    def _check_defer(value: str | None, now: dt.datetime) -> str | None:
        """Return a valid day to defer a task to, or ``None`` for none.

        A day already gone is refused: deferring to the past would set nothing
        aside, and it is more likely a mistyped year than a wish.
        """
        if value is None or not str(value).strip():
            return None
        day = str(value).strip()
        if not is_date(day):
            raise BadRequestError(f"invalid defer_until {value!r}: use YYYY-MM-DD")
        if day < now.date().isoformat():
            raise BadRequestError(
                f"defer_until {day} has already passed: give today or a later day,"
                " or an empty text to remove it"
            )
        return day

    @staticmethod
    def _check_closed(
        agent: Agent, task: Note, value: str, status: str, note: str, now: dt.datetime
    ) -> str:
        """Return a valid corrected closing day, or refuse the correction."""
        if agent.role not in (Role.OWNER, Role.CURATOR):
            raise PermissionDeniedError(
                "only the owner or the curator corrects the day a task was closed"
            )
        if status not in _FINISHED:
            raise BadRequestError(f"only a finished task has a closing day; this one is {status!r}")
        day = str(value).strip()
        if not is_date(day):
            raise BadRequestError(f"invalid closed {value!r}: use YYYY-MM-DD")
        if day > now.date().isoformat():
            raise BadRequestError(f"closed {day} has not come yet: give today or an earlier day")
        opened = _field(task, "opened")
        if opened and is_date(opened) and day < opened:
            raise BadRequestError(f"closed {day} is before the task was opened, on {opened}")
        if not note:
            raise BadRequestError(
                "the closing day is corrected only with a note saying why; give one as the note"
            )
        return day

    @staticmethod
    def _check_triaged(value: str, status: str, now: dt.datetime) -> str | None:
        """Return a valid day of triage, or ``None`` to remove it."""
        if not str(value).strip():
            return None
        day = str(value).strip()
        if not is_date(day):
            raise BadRequestError(f"invalid triaged {value!r}: use YYYY-MM-DD")
        if day > now.date().isoformat():
            raise BadRequestError(f"triaged {day} has not come yet: give today or an earlier day")
        if status != "done":
            raise BadRequestError(f"only a task that is done is triaged; this one is {status!r}")
        return day

    @staticmethod
    def _task_body(title: str, body: str, done_when: str | None) -> str:
        """Return the text of a new task: a title, what it is, and when it is done."""
        parts = [f"# {title}"]
        text = (body or "").strip()
        if text:
            parts.append(text)
        when = (done_when or "").strip()
        if when:
            parts.append(f"**Done when:** {when}")
        return "\n\n".join(parts) + "\n"
