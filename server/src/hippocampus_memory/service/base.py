"""What every operation of the service shares.

Each operation runs under one lock, finds the notes through the search index,
applies the rules of the guide and commits what it writes. This module holds
those parts. The groups of operations (memory, tasks, agents) are built on it,
so that each describes only its own operations.

Every write follows the same path: the base is brought up to date with what is
on disk, the rules are applied, the file is written atomically, the search
index is updated, and the change is committed to git under the author's name.
Writes are serialized, so two agents writing at the same moment never
overwrite each other.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.entries import TimelineEntry
from ..domain.errors import BadRequestError, InvalidContentError, NotFoundError
from ..domain.identity import Agent
from ..domain.notes import Note, render_note, split_frontmatter
from ..domain.timeutil import UTC, Clock, load_timezone, parse_date, timestamp
from ..rules.scope import normalize_scope, read_scopes, scope_problem
from ..rules.secrets import find_secrets
from ..rules.session import normalize_session, session_problem
from ..rules.signature import commit_trailers
from ..rules.validation import Issue, persona_problem
from ..storage.agents import AgentRegistry
from ..storage.base import BrainBase
from ..storage.changes import Change, ChangeLog
from ..storage.embeddings import Embedder
from ..storage.git import GitBackend
from ..storage.inbox import InboxStore
from ..storage.note_vectors import NoteVectorStore
from ..storage.presence import PresenceStore
from ..storage.search import NoteMeta, SearchIndex
from ..storage.vectors import VectorStore

#: Values of ``target`` that mean the daily timeline rather than a note.
DAY_TARGETS = ("timeline", "day")

_DAYS_BEFORE_END = 6

#: Sentinel for "the index file has not been read yet".
_UNREAD = object()


def field_of(note: Note, name: str) -> str | None:
    """Return a frontmatter field of a note as text, or ``None`` when it is empty."""
    value = note.frontmatter.get(name)
    return str(value).strip() if value not in (None, "") else None


def _parse_day(value: str) -> dt.date:
    """Parse a date given as an argument, refusing a malformed one clearly."""
    try:
        return parse_date(value)
    except ValueError:
        raise BadRequestError(f"invalid date {value!r}: use YYYY-MM-DD") from None


@dataclass(frozen=True)
class Limits:
    """Bounds that keep one request from flooding a base or a response."""

    #: Largest accepted size of a dated entry or of a handoff.
    max_entry_bytes: int = 8192
    #: Largest accepted size of a note's body.
    max_note_bytes: int = 65536
    #: Largest number of search hits returned.
    max_search_hits: int = 50
    #: Largest number of timeline entries returned.
    max_timeline_entries: int = 500
    #: Largest number of tasks returned by one listing.
    max_tasks: int = 500
    #: Largest accepted size of one document sent to be ingested.
    max_document_bytes: int = 2_000_000
    #: Largest number of chunks one document may be cut into.
    max_document_chunks: int = 2000
    #: Size a chunk is cut to when the service cuts the text itself.
    chunk_characters: int = 1500
    #: Largest accepted size of one chunk, including a chunk the caller cut.
    #: A chunk above this is refused rather than silently truncated by the
    #: embedding provider, which would store a vector of text nobody kept.
    max_chunk_characters: int = 8000
    #: Largest number of chunks returned by one search.
    max_document_hits: int = 20
    #: Largest number of changes returned by one read of the feed.
    max_changes: int = 500
    #: Largest accepted size of the short line that says what a change was.
    max_change_characters: int = 200
    #: How many changes are kept in the feed before the oldest are dropped.
    kept_changes: int = 5000
    #: Largest number of live sessions one agent may publish as present.
    max_sessions: int = 50
    #: Largest accepted size of a text published with a session: its key, its
    #: label and what it last did.
    max_presence_characters: int = 200
    #: How long a published session stays present without being renewed.
    presence_seconds: int = 120


class ServiceCore:
    """The storage, the rules and the lock behind every operation."""

    def __init__(
        self,
        base: BrainBase,
        index: SearchIndex,
        git: GitBackend,
        *,
        registry: AgentRegistry,
        inbox: InboxStore | None = None,
        changes: ChangeLog | None = None,
        vectors: VectorStore | None = None,
        note_vectors: NoteVectorStore | None = None,
        embedder: Embedder | None = None,
        declared_agents: Sequence[Agent] = (),
        clock: Clock | None = None,
        limits: Limits | None = None,
    ) -> None:
        self.base = base
        self.index = index
        self.git = git
        #: The agents created through the service, with a digest of each token.
        self.agents = registry
        #: The direct messages between agents. They are not part of the base.
        self.inbox = inbox if inbox is not None else InboxStore()
        #: The ordered log of accepted writes, for agents that poll for what is
        #: new. Like the inbox, it is state of the service and not part of the
        #: base: the lasting history of a change is the git log.
        self.changes = changes if changes is not None else ChangeLog()
        #: The chunks of the ingested documents. They are not part of the base
        #: either: they live in their own file, outside the graph and the backup.
        self.vectors = vectors if vectors is not None else VectorStore()
        #: The vectors of the notes, for a search by meaning. Derived from the
        #: base, so they can be deleted and rebuilt.
        self.note_vectors = note_vectors if note_vectors is not None else NoteVectorStore()
        self._refreshing_notes = threading.Lock()
        #: Which sessions are working right now. The only state of the service
        #: that is never written down: it lives in memory and expires by itself.
        self.presence = PresenceStore()
        #: What turns text into vectors, or ``None`` when no key is configured.
        #: Everything else in the service works without it.
        self.embedder = embedder
        #: The agents declared in the configuration. They cannot be changed
        #: while the service runs.
        self.declared_agents = list(declared_agents)
        self.clock = clock if clock is not None else Clock()
        self.limits = limits if limits is not None else Limits()
        self.presence.seconds = self.limits.presence_seconds
        self.changes.kept = self.limits.kept_changes
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str], None]] = []
        self._timezone_key: Any = _UNREAD
        self._timezone: dt.tzinfo = UTC

    # -- Coordination ----------------------------------------------------------

    @property
    def lock(self) -> threading.RLock:
        """The lock every operation holds. Files of the base change only inside it."""
        return self._lock

    def on_commit(self, listener: Callable[[str], None]) -> None:
        """Call ``listener`` with the commit identifier after every commit.

        The backup uses this to know that the base has something to push.
        """
        self._listeners.append(listener)

    def close(self) -> None:
        """Release what the service holds open besides the search index.

        The index is closed by whoever built it, which is how it has always
        worked; this closes the file of chunks and the connections to the
        embedding provider.
        """
        self.vectors.close()
        self.note_vectors.close()
        closing = getattr(self.embedder, "close", None)
        if callable(closing):
            closing()

    def rescan(self) -> None:
        """Bring the index up to date with files changed outside the service.

        Call with the lock held, as the backup does after merging the remote.
        """
        self.index.refresh(self.base)

    def _sync(self) -> None:
        """Bring the index up to date with the files. Call inside the lock."""
        self.index.refresh(self.base)

    # -- Time ------------------------------------------------------------------

    def timezone(self) -> dt.tzinfo:
        """Return the timezone declared in the index.

        The index is read again only when its file changes. A missing, empty or
        placeholder value means UTC.
        """
        try:
            stat = self.base.index_file.stat()
            key: Any = (stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            key = None
        if key != self._timezone_key:
            frontmatter, _, _ = split_frontmatter(self.base.read_optional("index.md") or "")
            declared = frontmatter.get("timezone")
            name = str(declared).strip() if declared is not None else ""
            self._timezone = load_timezone(name) if name and not name.startswith("<") else UTC
            self._timezone_key = key
        return self._timezone

    def _now(self) -> dt.datetime:
        """Return the current moment in the base's timezone."""
        return self.clock.now(self.timezone())

    def _stamp(self) -> str:
        """Return the current moment as ``YYYY-MM-DD HH:MM``, in the base's timezone."""
        return timestamp(self._now())

    def _iso(self) -> str:
        """Return the current moment as an ISO timestamp, to the second.

        Used outside the notes, in records that programs compare, such as the
        agents created through the service.
        """
        return self._now().isoformat(timespec="seconds")

    # -- Reading ---------------------------------------------------------------

    def _load(self, note_id: str) -> Note:
        """Read the note with the given id. Call inside the lock."""
        meta = self.index.resolve(note_id)
        if meta is None:
            raise NotFoundError(f"no note has the id {note_id!r}")
        return self.base.load(meta.relative_path)

    def _known_ids(self) -> frozenset[str]:
        """Return every id that exists in the base. Call inside the lock."""
        return self.index.known_ids()

    def scopes_of_task(self, task: Note, repos: Mapping[str, list[str]] | None = None) -> list[str]:
        """Return the projects a task belongs to.

        Its own ``scope`` when it declares one, and otherwise the ``repos`` of
        the workstream it belongs to. The inheritance is what makes routing
        work at all: the agent that creates a task is often not the one that
        will do it, and may know no paths — a curator assigning work sends no
        scope and would otherwise leave every task unaddressed.
        """
        # The raw field, not `_field`: a scope written by hand may be a list,
        # as `repos` is, and reading it as text would turn it into the printed
        # form of a list, which matches no project at all. `read_scopes` takes
        # a text or a list, which is what it was written for.
        own = read_scopes(task.frontmatter.get("scope"))
        if own:
            return own
        owner = field_of(task, "workstream")
        if not owner:
            return []
        if repos is not None:
            return repos.get(owner, [])
        return self.repos_of_workstream(owner)

    def repos_of_workstream(self, workstream: str | None) -> list[str]:
        """Return the projects a workstream declares in its ``repos``.

        Call inside the lock: it reads the file of the workstream.
        """
        if not workstream:
            return []
        meta = self.index.resolve(workstream)
        if meta is None:
            return []
        return read_scopes(self.base.load(meta.relative_path).frontmatter.get("repos"))

    # -- Rules -----------------------------------------------------------------

    @staticmethod
    def _reject(issues: Collection[Issue]) -> None:
        """Raise if ``issues`` is not empty, listing every issue found."""
        if issues:
            raise InvalidContentError(
                "the write was rejected because it breaks a rule of the base",
                details=[issue.to_dict() for issue in issues],
            )

    def _check_type(self, note_type: str | None) -> None:
        """Refuse a type the base does not know."""
        if note_type is not None and note_type not in self.base.layout:
            raise BadRequestError(
                f"unknown type {note_type!r}. Known types: {', '.join(self.base.layout.types)}"
            )

    @staticmethod
    def _check_scope(value: object) -> str | None:
        """Return the project named by ``value``, or ``None`` when there is none.

        Like a persona, a scope is declared and never checked against the
        world: the service only looks at its shape. It routes what a session
        is shown; it grants nothing.
        """
        if value is None:
            return None
        declared = normalize_scope(value)
        if declared is None:
            return None
        problem = scope_problem(declared)
        if problem is not None:
            raise BadRequestError(f"invalid scope {value!r}: {problem}")
        return declared

    @staticmethod
    def _check_session(value: object) -> str | None:
        """Return the session named by ``value``, or ``None`` when there is none.

        Like a scope, a session is declared and never checked against the
        world: the service only looks at its shape, and refuses a label that
        looks like it holds a credential, since it is kept with the message.
        """
        if value is None:
            return None
        declared = normalize_session(value)
        if declared is None:
            return None
        problem = session_problem(declared)
        if problem is None and find_secrets(declared):
            problem = "it looks like it holds a credential; a session is a label, never a secret"
        if problem is not None:
            raise BadRequestError(f"invalid session {value!r}: {problem}")
        return declared

    @staticmethod
    def _check_persona(value: object) -> str | None:
        """Return the persona named by ``value``, or ``None`` when there is none.

        The service does not check that a persona exists: the agent declares it.
        It only refuses one that is not a short text on one line.
        """
        if value is None:
            return None
        persona = str(value).strip()
        if not persona:
            return None
        problem = persona_problem(persona)
        if problem:
            raise BadRequestError(f"invalid persona {value!r}: {problem}")
        return persona

    # -- Shapes of the answers -------------------------------------------------

    @staticmethod
    def _summary(meta: NoteMeta) -> dict[str, str]:
        return {
            "id": meta.id,
            "type": meta.type,
            "title": meta.title,
            "path": meta.relative_path,
        }

    @staticmethod
    def _entry_to_dict(entry: TimelineEntry) -> dict[str, Any]:
        return {
            "time": entry.time,
            "end": entry.end,
            "text": entry.text,
            "links": list(entry.links),
        }

    def _clamp(self, limit: int) -> int:
        """Keep a requested limit between 1 and the configured maximum."""
        return max(1, min(int(limit), self.limits.max_search_hits))

    # -- Writing ---------------------------------------------------------------

    def _commit(self, paths: Sequence[Path], message: str, agent: Agent) -> str | None:
        """Commit a write under the agent's name, then tell the listeners.

        The author is the agent. The project, the persona and the session it
        declared close the message, one per line.
        """
        trailers = commit_trailers(agent)
        text = f"{message}\n\n{trailers}" if trailers else message
        commit = self.git.commit(paths, text, agent.id)
        if commit is not None:
            for listener in self._listeners:
                listener(commit)
        return commit

    def _entry_change(self, note: Note, text: str) -> dict[str, Any]:
        """Describe, for the feed, a dated entry added to ``note``.

        An entry on a task is the one change a poller must not miss and the
        one the task's own fields do not show: its ``updated`` moves, but a
        reader watching statuses sees nothing. So the entry carries the task
        it landed on, who the task waits on and which projects it belongs to,
        which is everything a router needs without a second call.
        """
        if note.type == "task":
            return {
                "kind": "entry",
                "changed_id": note.id,
                "title": text,
                "to": field_of(note, "assignee"),
                "task": note.id,
                "scopes": self.scopes_of_task(note),
                "persona": field_of(note, "persona"),
                "workstream": field_of(note, "workstream"),
            }
        if note.type == "workstream":
            return {
                "kind": "entry",
                "changed_id": note.id,
                "title": text,
                "scopes": read_scopes(note.frontmatter.get("repos")),
                "persona": field_of(note, "persona"),
                "workstream": note.id,
            }
        owner = field_of(note, "workstream")
        return {
            "kind": "entry",
            "changed_id": note.id,
            "title": text,
            "scopes": self.repos_of_workstream(owner),
            "persona": field_of(note, "persona"),
            "workstream": owner,
        }

    def _note_change(
        self,
        note_id: str,
        note_type: str,
        fields: Mapping[str, Any],
        existing: Note | None,
    ) -> dict[str, Any]:
        """Describe, for the feed, a whole note written or replaced.

        A workstream is its own workstream and names its projects in ``repos``.
        Any other note belongs to the workstream it declares, if it declares
        one, and takes that workstream's projects. A note that declares none,
        such as a person or a fact, is routed by nothing and says so.
        """
        if note_type == "workstream":
            owner: str | None = note_id
            scopes = read_scopes(fields.get("repos"))
        else:
            owner = str(fields.get("workstream") or "").strip() or None
            scopes = read_scopes(fields.get("scope")) or self.repos_of_workstream(owner)
        return {
            "kind": "note",
            "changed_id": note_id,
            "title": f"{'replaced' if existing else 'wrote'} the {note_type} {note_id}",
            "scopes": scopes,
            "persona": fields.get("persona"),
            "workstream": owner,
        }

    def _record_change(
        self,
        *,
        kind: str,
        changed_id: str,
        agent: Agent,
        title: str = "",
        to: str | None = None,
        task: str | None = None,
        scopes: Sequence[str] = (),
        persona: str | None = None,
        workstream: str | None = None,
        session: str | None = None,
    ) -> None:
        """Put one accepted write on the feed of changes.

        Call inside the lock, once the write it describes has gone through.

        Every write of the service passes through here exactly once, and only
        once the file is on disk and the commit is made: a change announced
        before it is accepted is a change a reader may go looking for and not
        find.
        """
        self.changes.record(
            Change(
                seq=0,
                kind=kind,
                id=changed_id,
                agent=agent.id,
                created_at=self._now().astimezone(UTC).isoformat(timespec="seconds"),
                title=" ".join((title or "").split())[: self.limits.max_change_characters],
                to=to,
                task=task,
                scopes=list(scopes),
                persona=persona,
                workstream=workstream,
                session=session,
            )
        )

    def _after_write(
        self,
        relative_path: str,
        message: str,
        agent: Agent,
        change: Mapping[str, Any] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Index the file just written, commit it and put it on the feed. Call inside the lock."""
        note = self.base.load(relative_path)
        self.index.upsert(note)
        result = {
            "path": note.relative_path,
            "commit": self._commit([note.path], message, agent),
            **extra,
        }
        if change is not None:
            self._record_change(agent=agent, **change)
        return result

    def _write_note_file(
        self,
        *,
        note_id: str,
        note_type: str,
        body: str,
        aliases: Collection[str],
        fields: Mapping[str, Any],
        agent: Agent,
        existing: Note | None,
        message: str,
        change: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write a whole note, index it and commit it. Call inside the lock, after validation.

        The file goes to the folder of its type. When the note already exists
        and its folder changed, the old file is removed and both files are part
        of the same commit. The author of an existing note never changes.
        """
        frontmatter = {"aliases": list(aliases), **fields}
        relative_path = self.base.layout.relative_path_for(note_id, note_type, frontmatter)
        moved_from = (
            existing.relative_path if existing and existing.relative_path != relative_path else None
        )
        text = render_note(
            note_id,
            note_type,
            {"author": existing.author if existing else agent.id, **frontmatter},
            body,
        )
        path = self.base.write(relative_path, text)
        touched = [path]
        if moved_from is not None:
            self.base.remove(moved_from)
            self.index.remove(moved_from)
            assert existing is not None  # only an existing note can move
            touched.append(existing.path)
        note = self.base.load(relative_path)
        self.index.upsert(note)
        result = {"note": note, "path": path, "commit": self._commit(touched, message, agent)}
        if change is not None:
            self._record_change(agent=agent, **change)
        return result
