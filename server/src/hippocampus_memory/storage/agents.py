"""Agents created through the service, kept in a JSON file.

The agents declared in the configuration are fixed when the service starts. The
agents kept here are created at run time, by other agents, so that a new agent
can be admitted without editing a file or restarting the service.

Only a SHA-256 digest of each token is stored, so the file holds nothing that
grants access by itself. The clear token is returned once, to the agent that
created it, and never again. Revoking an agent keeps its record with the time
of revocation, which leaves a trail of who was admitted and who was removed.

The file is not part of the base and is never rebuilt: without it, the agents
created through the service lose access and have to be created again.
"""

from __future__ import annotations

import json
import os
import secrets as stdlib_secrets
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..domain.errors import StorageError
from ..domain.identity import (
    Agent,
    Role,
    digest_token,
    is_acceptable_token,
    is_valid_agent_id,
)

#: Format version of the file, for a later change of layout.
STORE_VERSION = 1


@dataclass(frozen=True)
class IssuedAgent:
    """An agent created through the service."""

    id: str
    role: Role
    #: SHA-256 digest of the token, in hexadecimal. The token itself is not kept.
    token_sha256: str
    #: Id of the agent that created it.
    created_by: str
    #: When it was created, as an ISO timestamp.
    created_at: str
    #: When it was revoked, as an ISO timestamp, or ``None`` while it is active.
    revoked_at: str | None = None

    @property
    def agent(self) -> Agent:
        """Return the agent without the parts that are not shown to callers."""
        return Agent(self.id, self.role)

    @property
    def is_active(self) -> bool:
        """Tell whether the agent's token is still accepted."""
        return self.revoked_at is None

    def to_dict(self) -> dict[str, Any]:
        """Return the record as sent to callers: never with the digest."""
        return {
            "id": self.id,
            "role": self.role.value,
            "source": "service",
            "created_by": self.created_by,
            "created_at": self.created_at,
            "revoked_at": self.revoked_at,
        }


class AgentRegistry:
    """The agents created through the service, persisted in one JSON file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._agents: list[IssuedAgent] = []
        self._load()

    # -- Reading and authenticating ----------------------------------------

    def _load(self) -> None:
        """Read the file. A missing file means no agent was created yet."""
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            agents = [
                IssuedAgent(
                    id=item["id"],
                    role=Role(item["role"]),
                    token_sha256=item["token_sha256"],
                    created_by=item["created_by"],
                    created_at=item["created_at"],
                    revoked_at=item.get("revoked_at"),
                )
                for item in data["agents"]
            ]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise StorageError(
                f"cannot read the file of created agents {self.path}: {exc}"
            ) from exc
        self._agents = agents

    def all(self) -> list[IssuedAgent]:
        """Return every agent created through the service, revoked ones included."""
        with self._lock:
            return list(self._agents)

    def get(self, agent_id: str) -> IssuedAgent | None:
        """Return the agent with the given id, or ``None``."""
        with self._lock:
            return next((agent for agent in self._agents if agent.id == agent_id), None)

    def authenticate(self, token: str) -> Agent | None:
        """Return the active agent that owns ``token``, or ``None``."""
        digest = digest_token(token).hex()
        with self._lock:
            for agent in self._agents:
                if agent.is_active and stdlib_secrets.compare_digest(digest, agent.token_sha256):
                    return agent.agent
        return None

    # -- Changing ----------------------------------------------------------

    def create(
        self, agent_id: str, role: Role, token: str, *, created_by: str, created_at: str
    ) -> IssuedAgent:
        """Record a new agent and return its record. Raises ``ValueError`` on bad input.

        The id must be new, or belong to an agent that was revoked.

        The clear ``token`` is used here only to compute the digest that is
        stored; it is the caller that returns it once to whoever created the
        agent.
        """
        if not is_valid_agent_id(agent_id):
            raise ValueError(
                f"invalid agent id {agent_id!r}: use 2 to 64 lowercase letters, digits or"
                " hyphens, starting with a letter or a digit"
            )
        if not is_acceptable_token(token):
            raise ValueError("the token must have at least 16 characters and no spaces")
        with self._lock:
            existing = self.get(agent_id)
            if existing is not None and existing.is_active:
                raise ValueError(
                    f"an agent with the id {agent_id!r} already exists;"
                    " revoke it before creating it again"
                )
            record = IssuedAgent(
                id=agent_id,
                role=role,
                token_sha256=digest_token(token).hex(),
                created_by=created_by,
                created_at=created_at,
            )
            if existing is not None:
                # A revoked agent created again under the same id replaces its record.
                self._agents.remove(existing)
            self._agents.append(record)
            self._save()
            return record

    def revoke(self, agent_id: str, revoked_at: str) -> IssuedAgent | None:
        """Stop accepting the token of an agent. Returns its record, or ``None``."""
        with self._lock:
            current = self.get(agent_id)
            if current is None or not current.is_active:
                return None
            record = IssuedAgent(**{**asdict(current), "revoked_at": revoked_at})
            self._agents[self._agents.index(current)] = record
            self._save()
            return record

    def _save(self) -> None:
        """Write the file atomically, readable by its owner only."""
        payload = {"version": STORE_VERSION, "agents": [asdict(agent) for agent in self._agents]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", text=True
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o600)
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
