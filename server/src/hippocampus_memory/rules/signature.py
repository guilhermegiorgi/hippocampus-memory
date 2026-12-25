"""How a write says who made it.

One token often serves many sessions, one per project, and every entry they
write used to be signed with the same id: the note said which agent wrote, and
not which of them. The session already declares its project and its persona, so
the service adds them to the signature, and nobody has to remember to::

    - 2026-01-31 09:41 Deployed version 1.2 (atlas; @acme · reviewer; observed: health check)

The id of the agent comes first and alone, as it always did, because that is
the part that is proved and the part every reader of a base looks for. What
follows the ``@`` is declared by the session and never checked: it tells two
sessions apart to a reader, and gives neither of them any permission.
"""

from __future__ import annotations

import re
import unicodedata

from ..domain.identity import Agent
from .scope import MAX_SCOPE_CHARACTERS
from .secrets import find_secrets

#: What comes before the project in a signature.
PROJECT_MARK = "@"

#: What separates the project from the persona.
PERSONA_MARK = " · "

#: What stands for the project when the session declares a persona alone.
NO_PROJECT = "-"

#: Longest name of a project or of a persona in a signature.
MAX_LABEL_CHARACTERS = 60

#: What may not be in a signature: the punctuation that closes it, that makes a
#: link or that starts a markup. The name comes from a header the client chose.
_UNSAFE = re.compile(r"[^\w.+-]+")

#: A person's own folder. A session opened there works on no project, and the
#: name of the folder is the name of the person, who is not the one signing.
_HOME = re.compile(r"^(?:/(?:home|Users)/[^/]+|/root|[A-Za-z]:[\\/]Users[\\/][^\\/]+)$")


def _label(value: str | None) -> str | None:
    """Return ``value`` as a short name that is safe inside a signature."""
    text = unicodedata.normalize("NFC", declared(value) or "")
    text = _UNSAFE.sub(" ", text).strip(" -")[:MAX_LABEL_CHARACTERS].strip(" -")
    return text if any(char.isalnum() for char in text) else None


def project_name(scope: str | None) -> str | None:
    """Return the short name of the project ``scope``, or ``None`` when it names none.

    It is the last folder of the path, which is what a person calls the
    project. The whole path stays in the commit.
    """
    path = (scope or "").strip().rstrip("/\\")
    if not path or _HOME.match(path):
        return None
    return _label(re.split(r"[/\\]", path)[-1])


def sign(agent: Agent, source: str = "") -> str:
    """Return the signature of a write by ``agent``, without the parentheses.

    ``source`` says who informed the fact or how it was checked.
    """
    project, persona = project_name(agent.scope), _label(agent.persona)
    parts = [agent.id]
    if project or persona:
        where = PROJECT_MARK + (project or NO_PROJECT)
        parts.append(where + (PERSONA_MARK + persona if persona else ""))
    if source:
        parts.append(source)
    return "; ".join(parts)


def declared(value: str | None) -> str | None:
    """Return what a session declared as one line, or ``None`` when it cannot be kept.

    A header reaches the notes and the history without passing the checks of what
    an agent writes, so they are made here. A value longer than any scope is
    dropped whole, since cut short it would name another project, and so is one
    that looks like a credential.
    """
    text = " ".join((value or "").split())
    if not text or not text.isprintable() or len(text) > MAX_SCOPE_CHARACTERS:
        return None
    return None if find_secrets(text) else text


def commit_trailers(agent: Agent) -> str:
    """Return the lines that end the commit of a write, or an empty text.

    The commit keeps what does not belong in a note: the whole path of the
    project, and the session, which means nothing once it is closed.
    """
    fields = (("Scope", agent.scope), ("Persona", agent.persona), ("Session", agent.session))
    return "\n".join(f"{name}: {text}" for name, value in fields if (text := declared(value)))
