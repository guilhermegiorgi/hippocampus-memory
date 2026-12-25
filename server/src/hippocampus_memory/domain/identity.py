"""Who writes to a base: agents, their roles, and how tokens are identified.

An agent is an id and a role. The id appears as the ``author`` of a note and as
the author of a git commit. The role decides what the agent may do; those rules
are in :mod:`hippocampus_memory.rules.auth`.

Roles are ordered. An owner outranks a curator, who outranks a collaborator.
That order is what stops an agent from admitting another one more powerful than
itself.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from enum import StrEnum

#: Shortest token accepted. Shorter tokens are too easy to guess.
MIN_TOKEN_LENGTH = 16

#: Start of every token issued by the service. A token that starts this way is
#: refused anywhere in a base, which keeps an issued token from being written
#: into a note by mistake.
TOKEN_PREFIX = "hc_"

_AGENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


class Role(StrEnum):
    """The role of an agent writing to a base."""

    OWNER = "owner"
    CURATOR = "curator"
    COLLABORATOR = "collaborator"


#: How much each role is trusted. A higher number means more is allowed.
ROLE_RANK: dict[Role, int] = {
    Role.COLLABORATOR: 1,
    Role.CURATOR: 2,
    Role.OWNER: 3,
}


@dataclass(frozen=True)
class Agent:
    """An identified agent."""

    #: The id used as ``author`` in notes and as the author of git commits.
    id: str
    role: Role
    #: What the session said about itself: the path of its project, the function
    #: it acts under and its own label. Declared by the client and never checked,
    #: so two sessions of one agent are the same agent and compare equal.
    scope: str | None = field(default=None, compare=False)
    persona: str | None = field(default=None, compare=False)
    session: str | None = field(default=None, compare=False)

    def to_dict(self) -> dict[str, str]:
        """Return the agent as the JSON payload used by both adapters."""
        return {"id": self.id, "role": self.role.value}


def is_valid_agent_id(agent_id: str) -> bool:
    """Tell whether ``agent_id`` can name an agent.

    An agent id is lowercase, uses digits and hyphens, and is 2 to 64 characters
    long.
    """
    return bool(_AGENT_ID_RE.match(agent_id))


def parse_role(value: object) -> Role:
    """Turn ``value`` into a role. Raises ``ValueError`` for any other text."""
    try:
        return Role(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(role.value for role in Role)
        raise ValueError(f"unknown role {value!r}; roles are: {allowed}") from None


def digest_token(token: str) -> bytes:
    """Return the SHA-256 digest of a token.

    Only digests are stored, by every store, so that no file or memory area
    holds a token in clear.
    """
    return hashlib.sha256(token.encode("utf-8")).digest()


def new_token() -> str:
    """Return a new random token for an agent."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def is_acceptable_token(token: str) -> bool:
    """Tell whether a token is long enough to be used."""
    return len(token) >= MIN_TOKEN_LENGTH and not any(char.isspace() for char in token)
