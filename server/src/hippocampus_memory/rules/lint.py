"""Checking a whole base against the rules of the guide.

Reading every note and reporting what is wrong with each one is how a base
stays trustworthy over time. The check is read-only: it reports problems and
never changes a file. Deciding what to do about them belongs to the curator.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from ..domain.layout import FINISHED_STATUSES, UNFINISHED_STATUSES
from ..domain.notes import Note
from ..domain.timeutil import is_date, parse_month
from ..storage.base import BrainBase
from ..storage.search import SearchIndex
from .secrets import find_secrets
from .state import MAX_STATE_BLOCKS, freshness, latest_state, state_blocks
from .tasks import idle_reason
from .titles import DEFAULT_EXCEPTIONS, exceptions_from, title_issues
from .validation import Issue, secret_issues

#: Days a State may stay behind the work before the base is said to be out of date.
STATE_BEHIND_DAYS = 3
TASK_TRIAGE_DAYS = 7
TASK_TRIAGE_BODY_BYTES = 1024


def lint_note(
    note: Note,
    base: BrainBase,
    known_ids: frozenset[str],
    title_exceptions: tuple[str, ...] = DEFAULT_EXCEPTIONS,
) -> list[Issue]:
    """Return every problem the rules find in one note.

    ``title_exceptions`` are the names a workstream title may carry as they are,
    as :func:`~.titles.exceptions_from` reads them from the index.
    """
    path = note.relative_path
    issues: list[Issue] = []
    for problem in note.problems:
        issues.append(Issue("format", problem, None, path))
    placement = base.layout.placement_problem(note)
    if placement:
        issues.append(Issue("placement", placement, None, path))

    # The index is the base's own configuration and has no author.
    if not note.author and note.type != "index":
        issues.append(
            Issue("missing-author", "the note does not say which agent wrote it", None, path)
        )
    contradicts = note.frontmatter.get("contradicts")
    if isinstance(contradicts, (list, tuple)) and contradicts:
        others = ", ".join(str(item) for item in contradicts)
        issues.append(
            Issue(
                "contradiction-open",
                f"the note is marked as contradicting {others};"
                " a decision of source of truth must settle which one prevails",
                None,
                path,
            )
        )
    spec = base.layout.get(note.type)
    if spec is not None:
        for name in spec.required:
            if not str(note.frontmatter.get(name) or "").strip():
                issues.append(
                    Issue(
                        "missing-field",
                        f"a note of type {note.type} requires the field {name!r}",
                        None,
                        path,
                    )
                )
        if note.type == "fact" and not str(note.frontmatter.get("verified") or "").strip():
            issues.append(
                Issue(
                    "unverified-fact",
                    "a fact has no verification date, so it is treated as unconfirmed",
                    None,
                    path,
                )
            )
        if note.type == "task":
            finished = note.status in FINISHED_STATUSES
            if finished and not str(note.frontmatter.get("closed") or "").strip():
                issues.append(
                    Issue(
                        "task-inconsistent",
                        "the task is finished but has no closing date;"
                        " change tasks through the service, or add a closed date",
                        None,
                        path,
                    )
                )
            if not finished and str(note.frontmatter.get("closed") or "").strip():
                issues.append(
                    Issue(
                        "task-inconsistent",
                        "the task is not finished but has a closing date;"
                        " change tasks through the service, or remove the closed date",
                        None,
                        path,
                    )
                )
        if note.type == "workstream" and latest_state(note.body) is None:
            issues.append(
                Issue(
                    "missing-state",
                    "a workstream has no dated state block, such as **State (2026-01-31):**",
                    None,
                    path,
                )
            )
        if note.type == "workstream":
            issues += title_issues(note.title, path, title_exceptions)
        if note.size_bytes > spec.max_bytes:
            issues.append(
                Issue(
                    "note-large",
                    f"the note has {note.size_bytes} bytes, above the {spec.max_bytes}"
                    " of its reference size; see section 9 of the guide: split it by"
                    " subject, or summarize its oldest dated blocks",
                    None,
                    path,
                )
            )
    if note.type == "timeline-daily" and not is_date(note.id):
        issues.append(Issue("format", "the file name of a daily note must be a date", None, path))
    if note.type == "timeline-monthly":
        try:
            parse_month(note.id)
        except ValueError:
            issues.append(
                Issue("format", "the file name of a monthly note must be a month", None, path)
            )

    issues += secret_issues(note.raw, path)
    for target in note.links():
        if target != note.id and target not in known_ids:
            issues.append(
                Issue(
                    "broken-link",
                    f"the link [[{target}]] points to no note",
                    None,
                    path,
                )
            )
    return issues


def _open_tasks_of_closed_workstreams(base: BrainBase, index: SearchIndex) -> list[Issue]:
    """Report the unfinished tasks that belong to a workstream already completed.

    A workstream is closed when its note sits in ``workstreams/completed/``.
    """
    closed = {
        meta.id for meta in index.all("workstream") if "/completed/" in f"/{meta.relative_path}"
    }
    issues: list[Issue] = []
    for meta in index.with_field("task", "status", list(UNFINISHED_STATUSES)):
        note = base.load(meta.relative_path)
        owner = str(note.frontmatter.get("workstream") or "")
        if owner in closed:
            issues.append(
                Issue(
                    "task-inconsistent",
                    f"the task is {note.status} but its workstream [[{owner}]] is completed;"
                    " close the task or move it to another workstream",
                    None,
                    meta.relative_path,
                )
            )
    return issues


def _left_behind(
    base: BrainBase, index: SearchIndex, today: dt.date, curator: str | None
) -> list[Issue]:
    """Report the States the work went past, and the tasks that stopped.

    An agent hears about the State of its own workstream as it writes. This is
    for the curator, who looks after the ones no session opened again.
    """
    issues: list[Issue] = []
    by_workstream: dict[str, list[Note]] = {}
    for meta in index.all("task"):
        task = base.load(meta.relative_path)
        by_workstream.setdefault(str(task.frontmatter.get("workstream") or ""), []).append(task)
        reason = idle_reason(task, today)
        if reason is not None:
            issues.append(
                Issue(
                    "task-idle",
                    f"the task is {reason}; update it, finish it, or drop it with a note"
                    " saying why",
                    None,
                    meta.relative_path,
                )
            )
    for meta in index.all("workstream"):
        if "/active/" not in f"/{meta.relative_path}":
            continue
        note = base.load(meta.relative_path)
        fresh = freshness(note, by_workstream.get(meta.id, []), curator)
        if fresh.state is not None and fresh.days_behind >= STATE_BEHIND_DAYS:
            issues.append(
                Issue(
                    "state-behind",
                    f"the State is of {fresh.state.date} and {fresh.changes} changes came after"
                    f" it, the last on {(fresh.last_change or '')[:10]}; say where the work"
                    " stands with update_state",
                    None,
                    meta.relative_path,
                )
            )
        blocks = len(state_blocks(note.body))
        if blocks > MAX_STATE_BLOCKS:
            issues.append(
                Issue(
                    "state-blocks",
                    f"the workstream keeps {blocks} State blocks, above {MAX_STATE_BLOCKS};"
                    " summarize the oldest in one line each, with a link to their days",
                    None,
                    meta.relative_path,
                )
            )
    return issues


def _old_large_finished_tasks(
    base: BrainBase, index: SearchIndex, today: dt.date
) -> list[Issue]:
    """Warn about closed tasks whose operational history should be reviewed."""
    issues: list[Issue] = []
    for meta in index.with_field("task", "status", ["done"]):
        note = base.load(meta.relative_path)
        closed = str(note.frontmatter.get("closed") or "").strip()
        if not closed or not is_date(closed):
            continue
        triaged = str(note.frontmatter.get("triaged") or "").strip()
        if is_date(triaged) and triaged >= closed:
            # Reviewed after it was closed: the triage is done.
            continue
        age = (today - dt.date.fromisoformat(closed)).days
        body_bytes = len(note.body.encode("utf-8"))
        if age > TASK_TRIAGE_DAYS and body_bytes > TASK_TRIAGE_BODY_BYTES:
            issues.append(
                Issue(
                    "task-triage",
                    f"the task was closed on {closed} and its body has {body_bytes} bytes;"
                    " review it for triage while preserving its delivery reference,"
                    " then record the day with update_task(triaged=...)",
                    None,
                    meta.relative_path,
                )
            )
    return issues


def lint_base(
    base: BrainBase, index: SearchIndex, *, today: dt.date | None = None
) -> dict[str, Any]:
    """Check every note of a base and summarize the result.

    Returns the issues in path order and, for each issue code, how many times it
    occurs.
    """
    index.refresh(base)
    known_ids = index.known_ids()
    index_note = base.load("index.md") if base.index_file.is_file() else None
    exceptions = exceptions_from(index_note.frontmatter if index_note else None)
    issues: list[Issue] = []
    for meta in index.all():
        issues += lint_note(base.load(meta.relative_path), base, known_ids, exceptions)
    issues += _open_tasks_of_closed_workstreams(base, index)
    day = today or dt.date.today()
    curator = str(index_note.frontmatter.get("curator") or "") if index_note else ""
    issues += _left_behind(base, index, day, curator.strip() or None)
    issues += _old_large_finished_tasks(base, index, day)
    for note_id, paths in sorted(index.duplicates().items()):
        for path in paths:
            issues.append(
                Issue(
                    "duplicate-id",
                    f"the id {note_id!r} is also used by another file: {', '.join(paths)}",
                    None,
                    path,
                )
            )
    issues.sort(key=lambda issue: (issue.path, issue.line or 0, issue.code))
    summary: dict[str, int] = {}
    for issue in issues:
        summary[issue.code] = summary.get(issue.code, 0) + 1
    return {
        "notes_checked": len(known_ids),
        "issues": [issue.to_dict() for issue in issues],
        "summary": summary,
    }


__all__ = ["find_secrets", "lint_base", "lint_note"]
