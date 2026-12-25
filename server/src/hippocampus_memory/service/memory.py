"""The operations on the memory itself: reading the base and writing to it.

These are the operations the guide asks of any agent: read what matters before
working, search, follow links, read the timeline, and record as things happen.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Mapping
from typing import Any

from ..domain.entries import parse_daily_entries
from ..domain.errors import (
    BadRequestError,
    ConflictError,
    InvalidContentError,
    PermissionDeniedError,
)
from ..domain.identity import Agent
from ..domain.links import extract_links
from ..domain.notes import Note, body_without_title, render_note
from ..domain.timeutil import clock_time, timestamp, weekday
from ..rules.auth import CLOSING_STATUSES, Permissions
from ..rules.digest import RULES_DIGEST
from ..rules.lint import lint_base
from ..rules.passages import best_passage
from ..rules.scope import GENERAL_HANDOFF, handoff_path, normalize_scope
from ..rules.signature import sign
from ..rules.tasks import assignee_of
from ..rules.titles import exceptions_from, title_issues
from ..rules.validation import Issue, validate_note, validate_text
from .base import DAY_TARGETS, _parse_day
from .tasks import TaskOperations

_DAYS_BEFORE_END = 6


class MemoryOperations(TaskOperations):
    """Reading the base, and writing notes, entries and the session handoff."""

    # -- Reading ----------------------------------------------------------------

    def get_context(
        self,
        task: str | None = None,
        include_guide: bool = False,
        agent: Agent | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Return what an agent should read before working on ``task``.

        The payload holds the configuration declared in ``index.md``, the short
        rules, the text of the index and of the handoff, the active workstreams
        with how many unfinished tasks each one holds, and the size of the base.

        With ``agent``, the unfinished tasks assigned to it come along, since
        those are what it was working on. With ``task``, the task or the
        workstream it names comes in full, with the notes it links to and its
        unfinished tasks.

        With ``scope``, ``open_tasks`` holds only the work of that project and
        the work that names none, and ``other_scopes`` holds what is assigned
        to the same agent in another project. One token often runs several
        sessions at once, and ``open_tasks`` is where a session reads "mine"
        and starts something another session is already doing.

        With ``agent``, ``attention`` says what was left behind in the project:
        a State older than the work, tasks that stopped, messages unread for
        days, and a count of the same in the agent's other projects.
        """
        with self._lock:
            self._sync()
            index_note = self.base.load("index.md") if self.base.index_file.is_file() else None
            frontmatter = index_note.frontmatter if index_note else {}
            tasks = self._tasks()
            assigned = (
                [item for item in self._unfinished(tasks) if assignee_of(item) == agent.id]
                if agent is not None
                else []
            )
            session = normalize_scope(scope)
            elsewhere: list[Note] = []
            if session is not None:
                assigned, elsewhere = self._split_by_scope(assigned, session)
            mine = [self._task_dict(item) for item in assigned]
            curator = str(frontmatter.get("curator") or "").strip() or None
            payload: dict[str, Any] = {
                "base": {
                    "title": index_note.title if index_note else self.base.root.name,
                    **{
                        key: frontmatter.get(key)
                        for key in ("owner", "language", "timezone", "curator")
                    },
                },
                "agent": agent.to_dict() if agent is not None else None,
                "rules": RULES_DIGEST,
                "index": body_without_title(index_note.body).strip() if index_note else None,
                **self._handoffs_for(session),
                "active_workstreams": [
                    self.workstream_summary(meta, tasks, curator)
                    for meta in self.index.all("workstream")
                    if f"/{meta.relative_path}".count("/active/") == 1
                ],
                "open_tasks": mine,
                "inbox_unread": self.inbox.unread_count(agent.id) if agent is not None else 0,
                "stats": self.index.stats(),
                "task": None,
            }
            if session is not None:
                payload["scope"] = session
                payload["other_scopes"] = [self._task_dict(item) for item in elsewhere]
            if agent is not None:
                payload["attention"] = self._attention(agent, session, assigned, elsewhere, tasks)
            if task and task.strip():
                context = self.task_context(task.strip(), tasks)
                # A task that names nothing known leaves the context as it is.
                if context["workstream"] is not None or context["task"] is not None:
                    payload["task"] = context
            if include_guide:
                payload["guide"] = self.base.read_optional("AGENTS.md")
            return payload

    def find_notes(
        self,
        query: str,
        note_type: str | None = None,
        limit: int = 20,
        persona: str | None = None,
    ) -> dict[str, Any]:
        """Search the base for the words of ``query``.

        A note matches on its id, title, aliases or body. Hits are ranked by
        relevance, and a note whose id equals the query comes first. With
        ``persona``, only the notes that declare that persona are returned.
        """
        self._check_type(note_type)
        declared = self._check_persona(persona)
        with self._lock:
            self._sync()
            hits = self.index.search(
                query,
                note_type,
                self._clamp(limit),
                ("persona", declared) if declared else None,
            )
            hits = self._with_passages(hits, query)
        return {"query": query, "type": note_type, "persona": declared, "hits": hits}

    def _with_passages(self, hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
        """Give each hit the passage of its note that answers ``query``.

        Call inside the lock. A hit found by meaning may carry the chunk that
        matched, under ``_chunk``; it is used when the words of the query are
        not in the note, and never returned.
        """
        bodies = self.index.bodies([hit["path"] for hit in hits])
        enriched = []
        for hit in hits:
            chunk = hit.pop("_chunk", None)
            body = bodies.get(hit["path"])
            passage = best_passage(body_without_title(body), query, chunk) if body else None
            enriched.append({**hit, "passage": passage})
        return enriched

    def read_note(self, note_id: str) -> dict[str, Any]:
        """Return one note by id: frontmatter, body, links and format problems."""
        with self._lock:
            self._sync()
            return self._load(note_id).to_dict()

    def get_links(self, note_id: str) -> dict[str, Any]:
        """Return the links of a note in both directions.

        ``outgoing`` lists the notes it points to, marking those that do not
        exist. ``incoming`` lists the notes that point to it.
        """
        with self._lock:
            self._sync()
            note = self._load(note_id)
            outgoing: list[dict[str, Any]] = []
            for target in note.links():
                meta = self.index.resolve(target)
                entry: dict[str, Any] = {"id": target, "exists": meta is not None}
                if meta is not None:
                    entry.update(type=meta.type, title=meta.title, path=meta.relative_path)
                outgoing.append(entry)
            incoming = [
                self._summary(meta)
                for meta in self.index.with_text(note.id)
                if meta.id != note.id and note.id in self.base.load(meta.relative_path).links()
            ]
            return {"id": note.id, "outgoing": outgoing, "incoming": incoming}

    def get_timeline(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        about: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Return the timed entries of the daily notes in a period.

        ``date_from`` and ``date_to`` are ``YYYY-MM-DD`` and inclusive. When
        ``date_to`` is omitted it is today; when ``date_from`` is omitted the
        period starts six days before ``date_to``. With ``about``, only the
        entries that link to that note are returned.
        """
        end = _parse_day(date_to) if date_to else self._now().date()
        start = _parse_day(date_from) if date_from else end - dt.timedelta(days=_DAYS_BEFORE_END)
        if start > end:
            raise BadRequestError("the start date is after the end date")
        cap = min(int(limit), self.limits.max_timeline_entries)

        days: list[dict[str, Any]] = []
        count = 0
        truncated = False
        with self._lock:
            self._sync()
            notes = [
                meta
                for meta in self.index.all("timeline-daily")
                if start.isoformat() <= meta.id <= end.isoformat()
            ]
            for meta in notes:
                entries = parse_daily_entries(self.base.load(meta.relative_path).body)
                if about:
                    entries = [entry for entry in entries if about in entry.links]
                if not entries:
                    continue
                room = cap - count
                if room <= 0:
                    truncated = True
                    break
                if len(entries) > room:
                    entries = entries[:room]
                    truncated = True
                days.append({"date": meta.id, "entries": [self._entry_to_dict(e) for e in entries]})
                count += len(entries)
                if truncated:
                    break
        return {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "about": about,
            "days": days,
            "count": count,
            "truncated": truncated,
        }

    def lint(self) -> dict[str, Any]:
        """Check every note of the base against the rules and summarize the result."""
        with self._lock:
            return lint_base(self.base, self.index, today=self._now().date())

    def stats(self) -> dict[str, Any]:
        """Return how many notes the base holds, in total and by type."""
        with self._lock:
            self._sync()
            return self.index.stats()

    # -- Writing ----------------------------------------------------------------

    def append_entry(
        self,
        agent: Agent,
        target: str,
        text: str,
        source: str | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        """Append a dated entry to a note, or to the daily timeline.

        This is the write every role may use on any note. ``target`` is the id
        of the note, or ``timeline`` to write in the daily note of ``day``
        (today by default). An entry in a note carries the time, the author and
        the project its session declared::

            - 2026-01-31 09:41 Deployed version 1.2 (atlas; @acme; observed: health check)

        ``source`` says who informed or how the fact was checked. An entry in
        the daily timeline carries the clock time and the same attribution, so
        that a day written by several agents still says who wrote each line.
        """
        text = (text or "").strip()
        if not text:
            raise BadRequestError("text is empty")
        source_text = source.strip() if source and source.strip() else ""
        with self._lock:
            self._sync()
            now = self._now()
            issues = validate_text(text, self._known_ids(), self.limits.max_entry_bytes)
            self._reject(issues)
            attribution = sign(agent, source_text)
            if target in DAY_TARGETS:
                written = self._append_to_day(agent, now, text, day, attribution)
                return {**written, "follow_up": self._follow_up(*extract_links(text))}
            note = self._load(target)
            entry = f"- {timestamp(now)} {text} ({attribution})"
            self.base.write(note.relative_path, note.raw.rstrip("\n") + "\n" + entry + "\n")
            written = self._after_write(
                note.relative_path,
                f"append_entry: {note.id}",
                agent,
                change=self._entry_change(note, text),
                entry=entry,
            )
            return {**written, "follow_up": self._follow_up_of(note)}

    def _append_to_day(
        self, agent: Agent, now: dt.datetime, text: str, day: str | None, attribution: str
    ) -> dict[str, Any]:
        """Write an entry in the daily note. Call inside the lock."""
        date = _parse_day(day) if day else now.date()
        relative_path = self.base.layout.relative_path_for(date.isoformat(), "timeline-daily", {})
        if self.index.find_by_path(relative_path) is not None:
            existing = self.base.load(relative_path)
            raw, author = existing.raw, existing.author
        else:
            author = agent.id
            raw = render_note(
                date.isoformat(),
                "timeline-daily",
                {"aliases": [], "author": agent.id},
                f"# {date.isoformat()} ({weekday(date)})\n",
            )
        entry = f"- {clock_time(now)} {text} ({attribution})"
        # The first entry follows the heading after a blank line, as in the guide.
        separator = "\n" if "\n- " in raw else "\n\n"
        self.base.write(relative_path, raw.rstrip("\n") + separator + entry + "\n")
        result = self._after_write(
            relative_path,
            f"append_entry: timeline {date.isoformat()}",
            agent,
            change={"kind": "entry", "changed_id": date.isoformat(), "title": text},
            entry=entry,
        )
        # The entry is the caller's; the file of the day keeps the agent that
        # opened it, which is a different thing and is said apart.
        result["author"] = agent.id
        result["day_author"] = author
        return result

    def write_note(
        self,
        agent: Agent,
        note_id: str,
        note_type: str,
        body: str,
        aliases: Collection[str] = (),
        fields: Mapping[str, Any] | None = None,
        expected_version: str | None = None,
    ) -> dict[str, Any]:
        """Create or replace a whole note.

        ``expected_version`` is the ``version`` of the note as the agent read
        it. When the note changed since, the write is refused with a conflict
        that gives the current version, instead of erasing what another agent
        wrote meanwhile. An empty text means the note must not exist yet.
        Replacing a note without it still works, with a warning.

        The file is placed by the note's type, so an agent never chooses a
        folder. ``body`` is the Markdown after the frontmatter and must start
        with a level-one heading. ``fields`` holds extra frontmatter such as
        ``status`` or ``verified``; ``id``, ``type``, ``aliases`` and ``author``
        are set by the service.

        Replacing a note keeps its original author. A collaborator may replace
        only a note it created; changing a note's type or closing a workstream
        requires the curator or the owner. A task is created with
        :meth:`create_task`, and its status and its assignee change with the
        task operations.

        A note may declare a ``persona`` in ``fields``, the function the agent
        says it is acting under. The service only checks its shape, and an empty
        persona is left out, which is how a replacement removes it.
        """
        sent = dict(fields or {})
        if isinstance(sent.get("persona"), str):
            if sent["persona"].strip():
                sent["persona"] = sent["persona"].strip()
            else:
                # An empty persona means none, so the field is left out.
                del sent["persona"]
        clean_aliases = [str(alias).strip() for alias in aliases]
        with self._lock:
            self._sync()
            existing_meta = self.index.resolve(note_id)
            existing = self.base.load(existing_meta.relative_path) if existing_meta else None
            touches_task = note_type == "task" or (existing is not None and existing.type == "task")
            if touches_task and (existing is None or existing.type != note_type):
                raise InvalidContentError(
                    "a task is a note created with the task operations",
                    details=[
                        {
                            "code": "task-operation",
                            "message": "create a task with create_task; to change the type of a"
                            " task note, ask the curator to work on the file",
                        }
                    ],
                )
            fields = sent
            if existing is not None and existing.type == "task":
                fields, task_issues = self.guard_task_note(note_type, sent, existing)
                if task_issues:
                    raise InvalidContentError(
                        "the write was rejected because it breaks a rule of the base",
                        details=task_issues,
                    )
            if expected_version is not None:
                current = existing.version if existing is not None else ""
                if expected_version.strip() != current:
                    raise ConflictError(
                        f"{note_id!r} changed since it was read: expected version"
                        f" {expected_version.strip() or '(none: a new note)'!r}, current"
                        f" {current or '(none: the note does not exist)'!r}. Read it again,"
                        " merge your change with what is there now, and write it with the"
                        " current version; or add to it with append_entry"
                    )
            if existing is not None and not Permissions.may_replace_note(agent, existing):
                raise PermissionDeniedError(
                    f"a {agent.role.value} may only replace a note it created."
                    f" {note_id!r} was created by {existing.author!r};"
                    " use append_entry to add a dated entry, or ask the curator."
                )
            issues = validate_note(
                note_id=note_id,
                note_type=note_type,
                body=body,
                aliases=clean_aliases,
                fields=fields,
                layout=self.base.layout,
                known_ids=self._known_ids(),
                max_bytes=self.limits.max_note_bytes,
            )
            self._reject(issues)
            if existing is not None:
                status = str(fields.get("status") or "").lower()
                closing = status in CLOSING_STATUSES and status != existing.status
                if closing and not Permissions.may_close(agent):
                    raise PermissionDeniedError(
                        f"a {agent.role.value} may not close a workstream or a case;"
                        " only the owner decides that, or the curator on the owner's behalf."
                    )
                if existing.relative_path != self.base.layout.relative_path_for(
                    note_id, note_type, fields | {"aliases": clean_aliases}
                ) and not Permissions.may_move_note(agent):
                    raise PermissionDeniedError(
                        f"a {agent.role.value} may not change the type or the folder"
                        " of a note; ask the curator."
                    )
            result = self._write_note_file(
                note_id=note_id,
                note_type=note_type,
                body=body,
                aliases=clean_aliases,
                fields=fields,
                agent=agent,
                existing=existing,
                message=f"write_note: {note_id}",
                change=self._note_change(note_id, note_type, fields, existing),
            )
            written = result["note"]
            warnings = (
                title_issues(written.title, written.relative_path, self._title_exceptions())
                if note_type == "workstream"
                else []
            )
            if existing is not None and expected_version is None:
                warnings.append(
                    Issue(
                        "unchecked-replace",
                        "the note was replaced without expected_version, so a change another"
                        " agent made since you read it would have been erased. Pass the"
                        " version returned by read_note",
                        severity="warning",
                    )
                )
            return {
                "note": written.to_dict(),
                "commit": result["commit"],
                "warnings": [issue.to_dict() for issue in warnings],
                "follow_up": self._follow_up_of(written),
            }

    def delete_note(self, agent: Agent, note_id: str, reason: str) -> dict[str, Any]:
        """Delete a note, for the owner or for the curator at the owner's request.

        Deleting is never the first way out (section 9 of the guide): a note
        that stopped being true is superseded or closed instead. This is for a
        note that should not be in the base at all, such as a test note.

        ``reason`` says why, and goes in the commit and on the feed. A note that
        other notes link to is refused, with the list of those notes, because
        every link must resolve: fix them first. The index is never deleted.
        The file stays in the git history; removing a credential from the
        history is another operation.
        """
        reason = " ".join((reason or "").split())
        if not reason:
            raise BadRequestError("say why the note is deleted, in reason")
        if not Permissions.may_delete_note(agent):
            raise PermissionDeniedError(
                f"a {agent.role.value} may not delete a note; only the owner decides that,"
                " or the curator on the owner's behalf."
            )
        with self._lock:
            self._sync()
            note = self._load(note_id)
            if note.type == "index":
                raise BadRequestError(
                    "the index is the base's own configuration and is never deleted"
                )
            incoming = sorted(
                meta.id
                for meta in self.index.with_text(note.id)
                if meta.id != note.id and note.id in self.base.load(meta.relative_path).links()
            )
            if incoming:
                raise ConflictError(
                    f"{len(incoming)} note(s) link to {note.id!r}; remove or change those links"
                    " first, so that every link still resolves",
                    details=[{"id": item} for item in incoming],
                )
            change = self._note_change(note.id, note.type, note.frontmatter, None)
            self.base.remove(note.relative_path)
            self.index.remove(note.relative_path)
            commit = self._commit([note.path], f"delete_note: {note.id} ({reason})", agent)
            self._record_change(
                agent=agent,
                **{**change, "title": f"deleted the {note.type} {note.id}: {reason}"},
            )
            return {
                "id": note.id,
                "type": note.type,
                "path": note.relative_path,
                "deleted": True,
                "reason": reason,
                "commit": commit,
            }

    def _title_exceptions(self) -> tuple[str, ...]:
        """Return the names a workstream title may carry, with those the index adds.

        Call inside the lock.
        """
        index_note = self.base.load("index.md") if self.base.index_file.is_file() else None
        return exceptions_from(index_note.frontmatter if index_note else None)

    def _handoffs_for(self, session: str | None) -> dict[str, Any]:
        """Return the handoff a session reads. Call inside the lock.

        A session that declares its project reads the handoff of that project,
        and the handoff of the whole base under its own key, since that one may
        be another project's. A session without a project reads the handoff of
        the whole base, as it always did.
        """
        general = self.base.read_optional(GENERAL_HANDOFF)
        if session is None:
            return {"handoff": general, "handoff_scope": None}
        return {
            "handoff": self.base.read_optional(handoff_path(session)),
            "handoff_scope": session,
            "handoff_without_project": general,
        }

    def set_handoff(self, agent: Agent, content: str, scope: str | None = None) -> dict[str, Any]:
        """Write the session handoff.

        The handoff holds only what is not yet in a note. Its links must point
        to existing notes, and it holds no credential, like everything else.

        With ``scope``, the project of the session, the handoff is that
        project's own and replaces only the previous handoff of the same
        project: several sessions run at once, one per project, and each used
        to erase the handoff of the others. Without it, the handoff is the one
        of the whole base.
        """
        content = (content or "").strip("\n") + "\n"
        session = normalize_scope(scope)
        relative_path = handoff_path(session) if session is not None else GENERAL_HANDOFF
        with self._lock:
            self._sync()
            issues = validate_text(content, self._known_ids(), self.limits.max_entry_bytes)
            self._reject(issues)
            header = f"<!-- handoff written by {agent.id} at {timestamp(self._now())} -->\n"
            if session is not None:
                header += f"<!-- project: {session} -->\n"
            path = self.base.write(relative_path, header + content)
            result = {
                "path": relative_path,
                "scope": session,
                "commit": self._commit([path], "set_handoff", agent),
            }
            self._record_change(
                kind="note", changed_id="handoff", agent=agent, title="wrote the session handoff"
            )
            return result
