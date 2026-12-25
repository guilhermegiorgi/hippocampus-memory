"""Agents, tokens and what each role may do.

Every request reaching the service comes from an identified agent. The identity
is never taken from what a model says about itself: it comes from the token
that carried the request. That is what makes the ``author`` of a note and the
author of a git commit trustworthy.

An agent is admitted in one of two ways. It is declared in the configuration
(:class:`StaticTokenStore`), which is how the first agents are admitted, or it
is created through the service by another agent, which keeps it in
:class:`~hippocampus_memory.storage.agents.AgentRegistry`. :class:`CombinedTokenStore`
accepts a token from either.

Three roles exist, as in the guide:

- ``owner`` — the person who owns the base, or a tool acting for that person.
  May do anything.
- ``curator`` — the agent that keeps the base accurate. May correct any note,
  move and retype notes, and close a workstream on the owner's behalf.
- ``collaborator`` — any other agent. May read everything, create notes and
  append dated entries, but may not rewrite what another agent wrote.

Only the owner may admit curators. A curator may admit collaborators only, and
may revoke only collaborators. An agent never revokes itself.

The owner role is never granted through the service. An owner has nothing above
itself that could revoke it, so a token of that role, once leaked, would give
access for good. The owner role is granted by declaring it in the
configuration, which only the person who owns the base can change. For the same
reason, an agent never creates another one with a role as high as its own.
"""

from __future__ import annotations

import secrets as stdlib_secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from ..domain.identity import (
    ROLE_RANK,
    Agent,
    Role,
    digest_token,
    is_acceptable_token,
    is_valid_agent_id,
    parse_role,
)
from ..domain.notes import Note

#: Status values that close a workstream or a case.
CLOSING_STATUSES = frozenset({"completed", "resolved"})


@dataclass(frozen=True)
class AgentRecord:
    """An agent as declared in the configuration, together with its token."""

    agent_id: str
    role: Role
    token: str


class TokenStore(Protocol):
    """What the service needs to turn a token into an agent."""

    def authenticate(self, token: str) -> Agent | None:
        """Return the agent that owns ``token``, or ``None``."""
        ...  # pragma: no cover - protocol definition


class StaticTokenStore:
    """Agents declared in the configuration, each with a fixed token.

    Tokens are kept as SHA-256 digests, never in clear, and are compared with
    :func:`secrets.compare_digest`, so that neither the configuration in memory
    nor the time a comparison takes reveals a token.
    """

    def __init__(self, records: Iterable[AgentRecord]) -> None:
        self._agents: dict[bytes, Agent] = {}
        for record in records:
            if not is_valid_agent_id(record.agent_id):
                raise ValueError(
                    f"invalid agent id {record.agent_id!r}: use 2 to 64 lowercase letters,"
                    " digits or hyphens, starting with a letter or a digit"
                )
            if not is_acceptable_token(record.token):
                raise ValueError(
                    f"the token of agent {record.agent_id!r} must have at least 16"
                    " characters and no spaces"
                )
            self._agents[digest_token(record.token)] = Agent(record.agent_id, record.role)

    @classmethod
    def from_config(cls, config: object) -> StaticTokenStore:
        """Build a store from parsed JSON or YAML.

        Two shapes are accepted. A list of agents::

            [{"agent": "guilherme", "role": "owner", "token": "..."},
             {"agent": "support-bot", "role": "collaborator", "token": "..."}]

        or a mapping from agent id to its role and token::

            {"guilherme": {"role": "owner", "token": "..."}}
        """
        if isinstance(config, Mapping):
            records = [
                AgentRecord(
                    str(agent_id), parse_role(entry.get("role")), str(entry.get("token", ""))
                )
                for agent_id, entry in config.items()
            ]
        elif isinstance(config, (list, tuple)):
            records = [
                AgentRecord(
                    str(entry.get("agent", "")),
                    parse_role(entry.get("role")),
                    str(entry.get("token", "")),
                )
                for entry in config
            ]
        else:
            raise ValueError("agents configuration must be a list or a mapping")
        return cls(records)

    def authenticate(self, token: str) -> Agent | None:
        """Return the agent that owns ``token``, or ``None`` when it is unknown."""
        digest = digest_token(token)
        for known, agent in self._agents.items():
            if stdlib_secrets.compare_digest(digest, known):
                return agent
        return None

    def get(self, agent_id: str) -> Agent | None:
        """Return the declared agent with this id, or ``None``."""
        return next((agent for agent in self._agents.values() if agent.id == agent_id), None)

    def digest_of(self, agent_id: str) -> bytes | None:
        """Return the digest of the token of a declared agent, or ``None``."""
        return next(
            (digest for digest, agent in self._agents.items() if agent.id == agent_id), None
        )

    def agents(self) -> list[Agent]:
        """Return the declared agents, without any token."""
        return list(self._agents.values())

    def __len__(self) -> int:
        """Return how many agents are declared."""
        return len(self._agents)


class CombinedTokenStore:
    """A token store that looks a token up in several stores, in order.

    Used to accept both the agents declared in the configuration and those
    created through the service.
    """

    def __init__(self, *stores: TokenStore) -> None:
        self._stores = stores

    def authenticate(self, token: str) -> Agent | None:
        """Return the first agent that owns ``token``, or ``None``."""
        for store in self._stores:
            agent = store.authenticate(token)
            if agent is not None:
                return agent
        return None


class Permissions:
    """What each role may do."""

    @staticmethod
    def may_create_note(agent: Agent) -> bool:
        """Every role may create a note."""
        return True

    @staticmethod
    def may_append_entry(agent: Agent) -> bool:
        """Every role may append a dated entry to any note."""
        return True

    @staticmethod
    def may_set_handoff(agent: Agent) -> bool:
        """Every role may write the session handoff."""
        return True

    @staticmethod
    def may_replace_note(agent: Agent, existing: Note) -> bool:
        """The owner and the curator may replace any note.

        A collaborator may replace only a note it created itself. To change
        what another agent wrote, it appends a dated entry instead.
        """
        return agent.role in (Role.OWNER, Role.CURATOR) or existing.author == agent.id

    @staticmethod
    def may_move_note(agent: Agent) -> bool:
        """Only the owner and the curator may change the type of a note, which moves its file."""
        return agent.role in (Role.OWNER, Role.CURATOR)

    @staticmethod
    def may_delete_note(agent: Agent) -> bool:
        """Only the owner and the curator may delete a note, as section 13 of the guide says.

        The curator deletes at the owner's request; the service cannot check the
        request, so the deletion carries a reason, kept in the commit and the feed.
        """
        return agent.role in (Role.OWNER, Role.CURATOR)

    @staticmethod
    def may_close(agent: Agent) -> bool:
        """Only the owner and the curator may mark a workstream or a case as closed."""
        return agent.role in (Role.OWNER, Role.CURATOR)

    @staticmethod
    def may_create_agent(agent: Agent, role: Role) -> bool:
        """Tell whether ``agent`` may create an agent with the role ``role``.

        The owner role is never granted through the service. The owner may admit
        a curator, and a curator may admit a collaborator. An agent therefore
        never creates another one with a role as high as its own.
        """
        if role is Role.OWNER:
            return False
        return agent.role is Role.OWNER or ROLE_RANK[role] < ROLE_RANK[agent.role]

    @staticmethod
    def may_revoke_agent(agent: Agent, target: Agent) -> bool:
        """An agent may revoke another one only with a role lower than its own.

        An agent never revokes itself. Owners are never revoked through the
        service, because none is ever created through it: an owner is removed
        by changing the configuration. That rules out locking the base out of
        its owner.
        """
        return target.id != agent.id and ROLE_RANK[target.role] < ROLE_RANK[agent.role]
