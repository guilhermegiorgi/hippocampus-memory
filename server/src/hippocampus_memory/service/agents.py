"""The operations that admit agents.

An agent is admitted in one of two ways: it is declared in the configuration,
which is how the first agents are, or it is created through the service by
another agent. These operations are the second way. They change no note: an
agent and its token are not part of the base.
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)
from ..domain.identity import Role, is_valid_agent_id, new_token, parse_role
from ..rules.auth import Agent, Permissions
from .memory import MemoryOperations


class AgentOperations(MemoryOperations):
    """Creating, listing and revoking the agents created through the service."""

    def create_agent(self, agent: Agent, agent_id: str, role: str) -> dict[str, Any]:
        """Admit a new agent and return its token, once.

        The owner may create curators and collaborators; a curator may create
        collaborators only. The owner role is granted only by the configuration.
        The token appears in the answer and is not kept: only its digest is. An
        agent that lost its token is revoked and created again, which issues a
        new token.
        """
        try:
            new_role = parse_role(role)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc
        if not is_valid_agent_id(agent_id):
            raise BadRequestError(
                f"invalid agent id {agent_id!r}: use 2 to 64 lowercase letters, digits or"
                " hyphens, starting with a letter or a digit"
            )
        with self._lock:
            if new_role is Role.OWNER:
                raise PermissionDeniedError(
                    "the owner role is not granted through the service:"
                    " declare the agent in the configuration instead"
                )
            if not Permissions.may_create_agent(agent, new_role):
                raise PermissionDeniedError(
                    f"a {agent.role.value} may not create an agent with the role"
                    f" {new_role.value}: the owner creates curators and collaborators,"
                    " and a curator creates collaborators only"
                )
            if any(declared.id == agent_id for declared in self.declared_agents):
                raise ConflictError(
                    f"an agent with the id {agent_id!r} is declared in the configuration"
                )
            token = new_token()
            try:
                record = self.agents.create(
                    agent_id, new_role, token, created_by=agent.id, created_at=self._iso()
                )
            except ValueError as exc:
                raise ConflictError(str(exc)) from exc
            return {"agent": record.to_dict(), "token": token}

    def list_agents(self) -> dict[str, Any]:
        """Return the agents that may use the base.

        Agents declared in the configuration come first, marked as such, followed
        by those created through the service, revoked ones included. No token
        and no digest is ever part of the answer.
        """
        with self._lock:
            declared = [
                {"id": item.id, "role": item.role.value, "source": "configuration"}
                for item in self.declared_agents
            ]
            return {"agents": declared + [record.to_dict() for record in self.agents.all()]}

    def revoke_agent(self, agent: Agent, agent_id: str) -> dict[str, Any]:
        """Stop accepting the token of an agent created through the service.

        An agent may revoke only a role lower than its own, and never itself.
        An agent declared in the configuration is revoked by removing it from
        the configuration, which is also the only way to remove an owner.
        """
        with self._lock:
            if any(declared.id == agent_id for declared in self.declared_agents):
                raise ConflictError(
                    f"the agent {agent_id!r} is declared in the configuration;"
                    " remove it there to revoke it"
                )
            record = self.agents.get(agent_id)
            if record is None:
                raise NotFoundError(f"no agent has the id {agent_id!r}")
            if not record.is_active:
                raise ConflictError(f"the agent {agent_id!r} was already revoked")
            if record.id == agent.id:
                raise PermissionDeniedError("an agent may not revoke itself")
            if not Permissions.may_revoke_agent(agent, record.agent):
                raise PermissionDeniedError(
                    f"a {agent.role.value} may not revoke an agent with the role"
                    f" {record.role.value}: an agent revokes only a role lower than its own"
                )
            revoked = self.agents.revoke(agent_id, self._iso())
            return {"agent": revoked.to_dict() if revoked else record.to_dict()}
