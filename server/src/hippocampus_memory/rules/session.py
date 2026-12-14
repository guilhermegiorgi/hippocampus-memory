"""Which session of an agent a message is for.

One token often runs several sessions at once. The scope (:mod:`.scope`) tells
them apart when they work on different projects. Two sessions of the same
agent on the same project are not told apart by it: they share the inbox, and
a message meant for one is read, and marked as read, by the other.

A session is the answer, and it is optional. A connection that wants it sends
a short label of its own choosing: the id of a tab, a terminal, a
conversation. A message can then be addressed to that label, and is shown first
to the connection that declares it. A connection that declares none sees what
it sees today, so nothing changes for a client that does not need this.

The same two rules as the scope hold:

- **A session routes, it never authorizes.** It is declared by the client and
  proves nothing; the identity and the permissions stay with the token.
- **A session is opaque text.** The service only compares it, exactly.
"""

from __future__ import annotations

from typing import Any

#: Longest label a session may declare.
MAX_SESSION_CHARACTERS = 120


def normalize_session(value: Any) -> str | None:
    """Return ``value`` as a session label, or ``None`` when it names none."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def session_problem(value: Any) -> str | None:
    """Return why ``value`` is not a session label, or ``None`` when it is one."""
    if not isinstance(value, str):
        return "the session must be a text"
    session = normalize_session(value)
    if session is None:
        return "the session, when given, is not empty; leave the field out to say none"
    if len(session) > MAX_SESSION_CHARACTERS:
        return f"the session must be a text of at most {MAX_SESSION_CHARACTERS} characters"
    if "\n" in session or "\r" in session:
        return "the session is a text on one line"
    return None


def sessions_match(reader: str | None, addressed: str | None) -> bool:
    """Tell whether a message addressed to ``addressed`` belongs to session ``reader``.

    A message addressed to no session belongs to every session. A reader that
    declares no session is shown everything, as before sessions existed.
    """
    if addressed is None or reader is None:
        return True
    return reader == addressed
