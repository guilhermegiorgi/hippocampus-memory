"""Which project a session, a task or a message belongs to.

One token often serves several sessions at once, one per project. They share
an inbox and a list of tasks, and nothing in a message says which of them it
is for: a session reads a task meant for another and offers to start it.

A scope is the answer. A session says what it is working on — the path of its
project — and what it is shown is filtered by that: what matches, plus what
carries no scope at all. The rest is not hidden, only set apart, because a
filter that silently drops work is worse than no filter.

Two rules hold this together, and both matter:

- **A scope routes, it never authorizes.** It arrives in a header the client
  chooses, so it proves nothing about who is calling. The identity and the
  permissions stay with the token.
- **A scope is opaque text.** The service runs in a container, far from the
  machines whose paths these are. It never resolves a scope, never follows it
  and never checks that it exists; it only compares it, as text.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Any

#: Longest scope a session, a task or a message may declare.
MAX_SCOPE_CHARACTERS = 400

#: What separates the parts of a scope. Only the forward slash: a scope is
#: compared, not resolved, so the shape that travels over HTTP is the one used.
SEPARATOR = "/"

#: The handoff of the whole base, read by a session that declares no project.
GENERAL_HANDOFF = "handoff.md"

#: Folder of the handoffs of each project, at the root of the base.
HANDOFFS_FOLDER = "handoffs"

#: Longest readable part of the file name of a project's handoff.
_HANDOFF_NAME_CHARACTERS = 80


def handoff_path(scope: str) -> str:
    """Return the file of the handoff of the project ``scope``.

    The name keeps the end of the path, which is what tells projects apart to
    a reader, and a short digest of the whole scope, so that two paths that
    read alike never share a file.
    """
    readable = re.sub(r"[^a-z0-9]+", "-", scope.lower()).strip("-")[-_HANDOFF_NAME_CHARACTERS:]
    digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:8]
    name = f"{readable.strip('-')}-{digest}" if readable.strip("-") else digest
    return f"{HANDOFFS_FOLDER}/{name}.md"


def normalize_scope(value: Any) -> str | None:
    """Return ``value`` as a scope, or ``None`` when it names none.

    The text is trimmed and loses any trailing separator, so that the same
    project written with and without it compares equal. Nothing else is
    touched: the service does not resolve the path.
    """
    if value is None:
        return None
    text = str(value).strip()
    while len(text) > 1 and text.endswith(SEPARATOR):
        text = text[:-1]
    return text or None


def scope_problem(value: Any) -> str | None:
    """Return why ``value`` is not a scope, or ``None`` when it is one."""
    if not isinstance(value, str):
        return "the scope must be a text"
    scope = normalize_scope(value)
    if scope is None:
        return "the scope, when given, is not empty; leave the field out to say none"
    if len(scope) > MAX_SCOPE_CHARACTERS:
        return f"the scope must be a text of at most {MAX_SCOPE_CHARACTERS} characters"
    if "\n" in scope or "\r" in scope:
        return "the scope is a text on one line"
    return None


def scopes_match(one: str | None, other: str | None) -> bool:
    """Tell whether two scopes name the same work.

    They match when they are equal, and when one contains the other on a
    separator boundary, in either direction: a session opened in a subfolder
    of a project is working on that project, and a session opened at its root
    is working on the subfolder too. The bias is towards showing, because a
    scope that hides work is worse than one that shows a little extra.
    """
    first, second = normalize_scope(one), normalize_scope(other)
    if first is None or second is None:
        return False
    if first == second:
        return True
    short, long = sorted((first, second), key=len)
    return long.startswith(short + SEPARATOR)


def matches_any(session: str | None, declared: Sequence[str] | None) -> bool:
    """Tell whether ``session`` matches any of the scopes in ``declared``."""
    return any(scopes_match(session, scope) for scope in declared or ())


def read_scopes(value: Any) -> list[str]:
    """Return the scopes held in a frontmatter field, in order.

    A note declares one scope as a text and several as a list, so that a
    workstream with one repository is not forced to write a list of one.
    """
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    scopes = [normalize_scope(item) for item in items]
    return [scope for scope in scopes if scope is not None]
