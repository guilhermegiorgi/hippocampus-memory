"""A read-only snapshot for picking up work on one project."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from typing import Any

from ..domain.errors import BadRequestError
from ..domain.layout import UNFINISHED_STATUSES
from ..domain.notes import Note, body_without_title
from ..rules.scope import matches_any, normalize_scope, read_scopes
from .memory import MemoryOperations

DEFAULT_PROJECT_CONTEXT_LIMIT = 5
MAX_PROJECT_CONTEXT_LIMIT = 10

_STATE = re.compile(
    r"^[ \t]*(?:\*\*|#{2,6}[ \t]+)?State \((\d{4}-\d{2}-\d{2})\)"
    r"(?::\*\*|\*\*:?|:)?[ \t]*(?:[—–][ \t]*)?",
    re.MULTILINE,
)
_SECTION = re.compile(r"^[ \t]*(?:#{1,6}[ \t]|\*\*[^*\n]+\*\*)", re.MULTILINE)


def _excerpt(value: str, limit: int = 240) -> str:
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _definition(note: Note) -> str:
    return _excerpt(body_without_title(note.body).strip().partition("\n\n")[0])


def _source(note: Note) -> dict[str, str]:
    return {
        "id": note.id,
        "type": note.type,
        "title": _excerpt(note.title, 100),
        "path": note.relative_path,
    }


def _latest_state(note: Note) -> dict[str, str] | None:
    latest: dict[str, str] | None = None
    for match in _STATE.finditer(note.body):
        try:
            date = dt.date.fromisoformat(match[1]).isoformat()
        except ValueError:
            continue
        end = _SECTION.search(note.body, match.end())
        text = _excerpt(note.body[match.end() : end.start() if end else len(note.body)])
        if text and (latest is None or date >= latest["date"]):
            latest = {"date": date, "text": text}
    return latest


def _references(note: Note, field: str) -> list[str]:
    value = note.frontmatter.get(field)
    values = value if isinstance(value, list) else [value]
    return [item for item in values if isinstance(item, str)]


class ProjectContextOperations(MemoryOperations):
    """Read a bounded summary without loading the global index text or handoff."""

    def get_project_context(
        self, project_id: str, limit: int = DEFAULT_PROJECT_CONTEXT_LIMIT
    ) -> dict[str, Any]:
        """Return a project or workstream by exact id, with sources for resuming work."""
        if not 1 <= limit <= MAX_PROJECT_CONTEXT_LIMIT:
            raise BadRequestError(f"limit must be between 1 and {MAX_PROJECT_CONTEXT_LIMIT}")
        with self._lock:
            self._sync()
            project = self._load(project_id)
            if project.type not in {"project", "workstream"}:
                raise BadRequestError(f"{project_id!r} must name a project or a workstream")

            related = self._project_links(project, {"workstream", "decision", "task"})
            workstreams = (
                [project]
                if project.type == "workstream"
                else [note for note in related.values() if note.type == "workstream"]
            )
            workstreams.sort(key=lambda note: (note.status != "active", note.id))

            decisions = {key: note for key, note in related.items() if note.type == "decision"}
            for stream in workstreams:
                if stream.id != project.id:
                    decisions.update(self._project_links(stream, {"decision"}))
            current_decisions = self._current_project_decisions(decisions)
            tasks = self._project_tasks(project, workstreams, related)

            return {
                "project": {**_source(project), "summary": _definition(project)},
                "workstreams": [
                    {**_source(note), "status": note.status, "state": _latest_state(note)}
                    for note in workstreams[:limit]
                ],
                "open_tasks": tasks[:limit],
                "decisions": [
                    {
                        **_source(note),
                        "summary": _definition(note),
                        "contradicts": _references(note, "contradicts")[:limit],
                    }
                    for note in current_decisions[:limit]
                ],
                "truncated": any(
                    len(rows) > limit for rows in (workstreams, tasks, current_decisions)
                ),
            }

    def _project_links(self, source: Note, kinds: set[str]) -> dict[str, Note]:
        """Gather direct links in both directions, checking exact incoming links."""
        links: dict[str, Note] = {}
        for target in source.links():
            meta = self.index.resolve(target)
            if meta is not None and meta.type in kinds and meta.id != source.id:
                links[meta.id] = self.base.load(meta.relative_path)
        for meta in self.index.with_text(source.id):
            if meta.type not in kinds or meta.id == source.id or meta.id in links:
                continue
            candidate = self.base.load(meta.relative_path)
            if source.id in candidate.links():
                links[meta.id] = candidate
        return links

    def _project_tasks(
        self, project: Note, workstreams: Iterable[Note], linked: dict[str, Note]
    ) -> list[dict[str, Any]]:
        repos = {note.id: read_scopes(note.frontmatter.get("repos")) for note in workstreams}
        scopes = [scope for paths in repos.values() for scope in paths]
        tasks = []
        for meta in self.index.with_field("task", "status", UNFINISHED_STATUSES):
            task = linked.get(meta.id) or self.base.load(meta.relative_path)
            details = self._task_dict(task)
            scope = normalize_scope(details["scope"])
            matches = details["workstream"] in repos or task.id in linked
            if scope and scopes:
                matches = matches_any(scope, scopes)
            elif scope and project.type == "project":
                # Membership in a shared workstream cannot identify the task's project.
                matches = task.id in linked
            if matches:
                tasks.append(
                    {
                        **_source(task),
                        **{
                            key: details[key]
                            for key in ("status", "assignee", "workstream", "due", "defer_until")
                        },
                    }
                )
        priority = {"doing": 0, "blocked": 1, "open": 2}
        return sorted(tasks, key=lambda task: (priority[task["status"]], task["id"]))

    def _current_project_decisions(self, decisions: dict[str, Note]) -> list[Note]:
        """Follow reverse supersedes links even when the replacement omits the project link."""
        frontier = list(decisions)
        replaced: set[str] = set()
        while frontier:
            following = []
            for meta in self.index.with_field("decision", "supersedes", frontier):
                note = decisions.get(meta.id) or self.base.load(meta.relative_path)
                replaced.update(_references(note, "supersedes"))
                if meta.id not in decisions:
                    decisions[meta.id] = note
                    following.append(meta.id)
            frontier = following
        return [decisions[key] for key in sorted(decisions.keys() - replaced)]
