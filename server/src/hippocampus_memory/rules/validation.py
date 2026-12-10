"""Validation of the content an agent tries to write.

The rules come from the guide:

- a note's ``id`` is its file name, and every link must point to an existing
  note, because a link that resolves nowhere is not created;
- a note starts with a definition, which is a level-one heading;
- each type requires certain frontmatter fields;
- no credential ever enters the base.

Validation returns a list of issues instead of raising, so that an agent sees
everything wrong with a write at once and can fix it in one go.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from ..domain.identity import is_valid_agent_id
from ..domain.layout import Layout, is_valid_id
from ..domain.links import extract_links
from ..domain.notes import is_valid_key, title_of
from ..domain.timeutil import is_date, parse_month
from .secrets import find_secrets

#: Frontmatter fields the service fills in itself.
RESERVED_FIELDS = ("id", "type", "aliases", "author")

#: Frontmatter fields that name other notes. They are links by another name.
REFERENCE_FIELDS = ("supersedes", "contradicts")

_MAX_ALIAS_LENGTH = 120

#: Longest persona a note or a task may declare.
_MAX_PERSONA_LENGTH = 120


@dataclass(frozen=True)
class Issue:
    """One problem found in content or in a base.

    ``code`` is stable and machine-readable, ``message`` explains it to the
    agent, and ``line`` and ``path`` locate it when they apply. ``severity`` is
    ``"warning"`` for a problem that is reported but never blocks a write; it is
    left out for the others.
    """

    code: str
    message: str
    line: int | None = None
    path: str = ""
    severity: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the issue as the JSON payload used by both adapters."""
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.line is not None:
            payload["line"] = self.line
        if self.path:
            payload["path"] = self.path
        if self.severity:
            payload["severity"] = self.severity
        return payload


def secret_issues(text: str, path: str = "") -> list[Issue]:
    """Return an issue for each place in ``text`` that looks like a credential."""
    return [
        Issue(
            "secret",
            f"line {finding.line} looks like a credential ({finding.pattern})."
            " Say where the credential is kept, never its value.",
            finding.line,
            path,
        )
        for finding in find_secrets(text)
    ]


def link_issues(text: str, known_ids: Collection[str], path: str = "") -> list[Issue]:
    """Return an issue for each link in ``text`` that points to no existing note."""
    return [
        Issue(
            "broken-link",
            f"the link [[{target}]] points to no note. Create that note first, or remove the link.",
            None,
            path,
        )
        for target in extract_links(text)
        if target not in known_ids
    ]


def validate_text(text: str, known_ids: Collection[str], max_bytes: int) -> list[Issue]:
    """Check the rules that apply to any text written into a note.

    A credential is never accepted, every link must resolve, and the text must
    stay within ``max_bytes`` so that one write cannot flood a note.
    """
    issues: list[Issue] = []
    if len(text.encode("utf-8")) > max_bytes:
        issues.append(
            Issue("text-too-large", f"text is larger than the {max_bytes} bytes allowed per write")
        )
    issues += secret_issues(text)
    issues += link_issues(text, known_ids)
    return issues


def _as_ids(value: Any) -> list[str]:
    """Return the note ids named by a reference field, given as text or as a list."""
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _is_value(value: Any) -> bool:
    if isinstance(value, (str, int, float, bool)):
        return True
    return isinstance(value, (list, tuple)) and all(
        isinstance(item, (str, int, float, bool)) for item in value
    )


def persona_problem(value: Any) -> str | None:
    """Return why ``value`` is not a persona, or ``None`` when it is one.

    A persona is a short text on one line, such as ``marketing``. The service
    only checks that shape: it never checks that the persona exists, because the
    agent declares it and the token remains the identity.
    """
    if not isinstance(value, str):
        return "the persona must be a text"
    if not value.strip():
        return "the persona, when given, is not empty; leave the field out to say none"
    if len(value.strip()) > _MAX_PERSONA_LENGTH or "\n" in value or "\r" in value:
        return (
            "the persona must be a text of at most"
            f" {_MAX_PERSONA_LENGTH} characters, on one line, such as 'marketing'"
        )
    return None


def validate_note(
    *,
    note_id: str,
    note_type: str,
    body: str,
    aliases: Collection[str],
    fields: Mapping[str, Any],
    layout: Layout,
    known_ids: Collection[str],
    max_bytes: int,
) -> list[Issue]:
    """Check a note an agent wants to create or replace.

    ``fields`` holds the frontmatter fields other than ``id``, ``type``,
    ``aliases`` and ``author``, which the service fills in itself. ``known_ids``
    is the set of ids that exist in the base, used to check that links resolve.
    """
    issues: list[Issue] = []
    if not is_valid_id(note_id):
        issues.append(
            Issue(
                "invalid-id",
                "the id must use lowercase letters, digits and hyphens,"
                " start and end with a letter or a digit, and be at most 120 characters long",
            )
        )
    spec = layout.get(note_type)
    if spec is None:
        issues.append(
            Issue(
                "unknown-type",
                f"unknown type {note_type!r}. Known types: {', '.join(layout.types)}",
            )
        )
    elif spec.fixed_filename and note_id != spec.fixed_filename.removesuffix(".md"):
        # A type with a fixed file has one note only. Another id would be
        # written over that file, replacing the note that lives there.
        fixed_id = spec.fixed_filename.removesuffix(".md")
        issues.append(
            Issue(
                "fixed-file-id",
                f"a note of type {note_type} is the file {spec.fixed_filename}, so its id"
                f" must be {fixed_id!r}; choose another type for {note_id!r}",
            )
        )
    if title_of(body) is None:
        issues.append(
            Issue("missing-title", "the body must start with a level-one heading: # Title")
        )
    for alias in aliases:
        if not str(alias).strip() or len(str(alias)) > _MAX_ALIAS_LENGTH or "\n" in str(alias):
            issues.append(
                Issue("invalid-alias", f"alias {alias!r} must be a short single-line name")
            )
    for key, value in fields.items():
        if key in RESERVED_FIELDS:
            issues.append(
                Issue(
                    "reserved-field",
                    f"the field {key!r} is set by the service; do not send it",
                )
            )
        elif not is_valid_key(key):
            issues.append(Issue("invalid-field", f"the field name {key!r} has invalid characters"))
        if not _is_value(value):
            issues.append(
                Issue(
                    "invalid-field-value",
                    f"the value of {key!r} must be a string, a number, a boolean,"
                    " or a list of those",
                )
            )
    if fields.get("persona") is not None:
        problem = persona_problem(fields["persona"])
        if problem:
            issues.append(Issue("invalid-field-value", problem))
    # The reference fields of every type, then those of this one, such as the
    # workstream of a task.
    references = REFERENCE_FIELDS + (spec.references if spec is not None else ())
    for field in references:
        for target in _as_ids(fields.get(field)):
            if target not in known_ids:
                issues.append(
                    Issue("broken-link", f"the field {field} points to no note: {target}")
                )

    if spec is not None:
        for name in spec.required:
            if not str(fields.get(name) or "").strip():
                issues.append(
                    Issue(
                        "missing-field", f"a note of type {note_type} requires the field {name!r}"
                    )
                )
        if spec.statuses:
            status = str(fields.get("status") or "").strip().lower()
            if status and status not in spec.statuses:
                allowed = ", ".join(spec.statuses)
                issues.append(Issue("invalid-status", f"status must be one of: {allowed}"))

    if note_type == "timeline-daily" and not is_date(note_id):
        issues.append(Issue("invalid-id", "the id of a daily note is its date: YYYY-MM-DD"))
    if note_type == "timeline-monthly":
        try:
            parse_month(note_id)
        except ValueError:
            issues.append(Issue("invalid-id", "the id of a monthly note is its month: YYYY-MM"))
    if note_type == "comms" and fields.get("date") and not is_date(str(fields["date"])):
        issues.append(Issue("invalid-field-value", "the date of a conversation must be YYYY-MM-DD"))
    if note_type == "task":
        for name in ("opened", "closed", "due", "defer_until"):
            if fields.get(name) and not is_date(str(fields[name])):
                issues.append(
                    Issue("invalid-field-value", f"the {name} date of a task must be YYYY-MM-DD")
                )
        assignee = fields.get("assignee")
        if assignee and not is_valid_agent_id(str(assignee)):
            issues.append(
                Issue(
                    "invalid-field-value",
                    "the assignee of a task is the id of an agent, such as 'atlas'",
                )
            )

    issues += validate_text(body, known_ids, max_bytes)
    rendered_fields = "\n".join(f"{key}: {value}" for key, value in fields.items())
    issues += secret_issues(rendered_fields)
    return issues
