"""The operations on recorded procedures: "muscle memory" for agents.

``record_procedure`` turns a flow an agent carried out through a screen into a
note of type ``procedure``, in two levels (see :mod:`..rules.recording`). The
note is the readable steps; when the flow is stable it also holds a replay
script. ``get_replay`` returns that script as data for an agent to run with its
own screen tools. The service never runs a screen itself and never holds a
secret: a step that needs one carries a variable, and the agent that replays
fills it in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..domain.errors import BadRequestError, ConflictError, NotFoundError, PermissionDeniedError
from ..domain.identity import Agent
from ..domain.layout import is_valid_id
from ..rules import recording
from ..rules.auth import Permissions
from ..rules.validation import validate_note
from .base import ServiceCore


class RecorderOperations(ServiceCore):
    """Recording a flow as a procedure, and reading its replay script."""

    def record_procedure(
        self,
        agent: Agent,
        procedure_id: str,
        title: str,
        steps: Sequence[Mapping[str, Any]],
        purpose: str = "",
        stable: bool = False,
        aliases: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Record a flow as a procedure and return it.

        ``steps`` are what the agent did, each with an ``action`` (open, click,
        type, select, press, scroll, wait, assert), a ``target`` and, when the
        action needs one, a ``value`` or a ``variable``. What is typed into a
        private field, or is secret, is a variable, never a value. With
        ``stable`` the note also carries a replay script. Every role may record a
        new procedure; replacing one follows the rule of any note: the author, the
        curator and the owner.
        """
        title = " ".join((title or "").split())
        if not title:
            raise BadRequestError("a recording needs a title")
        if not is_valid_id(procedure_id):
            raise BadRequestError(
                f"invalid procedure id {procedure_id!r}: use lowercase letters, digits and"
                " hyphens, start and end with a letter or a digit"
            )
        parsed, step_issues = recording.parse_steps(steps)
        self._reject(step_issues)
        body = recording.render_body(title, purpose, parsed, stable=stable, recorded_by=agent.id)
        fields: dict[str, Any] = {"replay": "stable"} if stable else {}
        clean_aliases = [str(alias).strip() for alias in aliases]
        with self._lock:
            self._sync()
            existing_meta = self.index.resolve(procedure_id)
            existing = self.base.load(existing_meta.relative_path) if existing_meta else None
            if existing is not None:
                if existing.type != "procedure":
                    raise ConflictError(
                        f"the id {procedure_id!r} belongs to a {existing.type or 'note'},"
                        " not to a procedure"
                    )
                if not Permissions.may_replace_note(agent, existing):
                    raise PermissionDeniedError(
                        f"a {agent.role.value} may only replace a note it created."
                        f" {procedure_id!r} was created by {existing.author!r}."
                    )
            self._reject(
                validate_note(
                    note_id=procedure_id,
                    note_type="procedure",
                    body=body,
                    aliases=clean_aliases,
                    fields=fields,
                    layout=self.base.layout,
                    known_ids=self._known_ids(),
                    max_bytes=self.limits.max_note_bytes,
                )
            )
            result = self._write_note_file(
                note_id=procedure_id,
                note_type="procedure",
                body=body,
                aliases=clean_aliases,
                fields=fields,
                agent=agent,
                existing=existing,
                message=f"record_procedure: {procedure_id}",
                change={
                    "kind": "note",
                    "changed_id": procedure_id,
                    "title": f"recorded the procedure {title}",
                },
            )
            return {
                "note": result["note"].to_dict(),
                "commit": result["commit"],
                "variables": recording.variables_of(parsed),
                "replayable": stable,
            }

    def get_replay(self, procedure_id: str) -> dict[str, Any]:
        """Return the replay script of a procedure: its steps as data and its variables.

        The script has placeholders where a value is private; the caller fills
        them in. A procedure recorded without ``stable`` has no script.
        """
        with self._lock:
            self._sync()
            note = self._load(procedure_id)
            if note.type != "procedure":
                raise BadRequestError(
                    f"the note {procedure_id!r} is a {note.type or 'note'}, not a procedure"
                )
            try:
                script = recording.extract_script(note.body)
            except ValueError as exc:
                raise BadRequestError(
                    f"the replay script of {procedure_id!r} is damaged: {exc}."
                    " Record the procedure again."
                ) from exc
            if script is None:
                raise NotFoundError(
                    f"the procedure {procedure_id!r} has no replay script: it was not recorded"
                    " as stable. Follow its steps by hand."
                )
            steps, _ = recording.parse_steps(script)
            return {
                "id": note.id,
                "title": note.title,
                "path": note.relative_path,
                "variables": recording.variables_of(steps),
                "steps": script,
            }
