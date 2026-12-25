"""Saying where a workstream stands.

Any agent that moves a workstream may say where it now stands, whoever wrote
the note. An entry adds a fact to the end of a note and leaves its State as it
was; replacing the note is for its author and the curator. Between the two
there was no way for the agent doing the work to keep the State true, so it did
not stay true. :meth:`StateOperations.update_state` is that way, and it takes
nothing from anybody: the State that was there stays in the note.
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import BadRequestError
from ..domain.identity import Agent
from ..domain.timeutil import timestamp
from ..rules.scope import matches_any, read_scopes
from ..rules.signature import sign
from ..rules.state import latest_state, place_state, render_state, state_problem
from ..rules.validation import validate_text
from .memory import MemoryOperations

_RESERVED_FIELDS = ("id", "type", "aliases", "author")


class StateOperations(MemoryOperations):
    """Writing the State of a workstream."""

    def update_state(
        self,
        agent: Agent,
        workstream_id: str,
        state: str,
        next: str | None = None,
        open: str | None = None,
        source: str | None = None,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Write the current State of a workstream. Every role may do it.

        ``state`` is where the work stands now, short enough to be read before
        starting; ``next`` is the next action and who can take it, and ``open``
        what is missing and on whom it depends. They are one dated block, signed
        by the agent, placed above the earlier ones, which stay as they are.
        When the same agent updates the State again on the same day, with nobody
        in between, the new block takes the place of the earlier one, which
        becomes a dated entry of the note and comes back in ``replaced``.

        ``repo`` is the project the workstream belongs to, added to its
        ``repos`` when it is not there. That is what lets a session in that
        project be told that this State is behind. It only adds: taking a
        project out changes who sees the tasks, and is for the note's author
        and the curator.
        """
        text = (state or "").strip()
        next_text, open_text = (next or "").strip(), (open or "").strip()
        problem = state_problem(text, next_text, open_text)
        if problem is not None:
            raise BadRequestError(problem)
        source_text = " ".join((source or "").split())
        declared = self._check_scope(repo)
        with self._lock:
            self._sync()
            note = self._load(workstream_id)
            if note.type != "workstream":
                raise BadRequestError(
                    f"the note {workstream_id!r} is a {note.type or 'note'}, not a workstream;"
                    " only a workstream has a State"
                )
            now = self._now()
            attribution = sign(agent, source_text)
            block = render_state(timestamp(now), text, next_text, open_text, attribution)
            self._reject(validate_text(block, self._known_ids(), self.limits.max_entry_bytes))
            body, replaced = place_state(note.body, block, agent.id, now.date().isoformat())
            fields = {
                key: value for key, value in note.frontmatter.items() if key not in _RESERVED_FIELDS
            }
            repos = read_scopes(fields.get("repos"))
            if declared is not None and not matches_any(declared, repos):
                repos.append(declared)
                fields["repos"] = repos
            result = self._write_note_file(
                note_id=note.id,
                note_type="workstream",
                body=body,
                aliases=note.aliases,
                fields=fields,
                agent=agent,
                existing=note,
                message=f"update_state: {note.id}",
                change=self._entry_change(note, f"State: {text}"),
            )
            written = result["note"]
            current = latest_state(written.body)
            return {
                "workstream": written.id,
                "path": written.relative_path,
                "state": current.to_dict() if current is not None else None,
                "replaced": replaced,
                "repos": repos,
                "commit": result["commit"],
                "follow_up": self._task_items(
                    task for task in self._tasks_of(written.id) if self._unfinished([task])
                ),
            }
