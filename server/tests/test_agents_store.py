"""Tests for the file that holds the agents created through the service."""

import json
import os
import stat
from pathlib import Path

import pytest

from hippocampus_memory.domain.errors import StorageError
from hippocampus_memory.domain.identity import Role
from hippocampus_memory.storage.agents import AgentRegistry

TOKEN = "hc_" + "a" * 40


def test_a_created_agent_keeps_a_digest_and_never_the_token(tmp_path: Path):
    registry = AgentRegistry(tmp_path / "agents.json")

    record = registry.create(
        "support-bot",
        Role.COLLABORATOR,
        TOKEN,
        created_by="guilherme",
        created_at="2026-12-03T14:05:00-04:00",
    )

    text = registry.path.read_text(encoding="utf-8")
    assert TOKEN not in text
    assert TOKEN.encode().hex() not in text
    assert json.loads(text)["agents"][0]["token_sha256"] == record.token_sha256
    assert record.to_dict() == {
        "id": "support-bot",
        "role": "collaborator",
        "source": "service",
        "created_by": "guilherme",
        "created_at": "2026-12-03T14:05:00-04:00",
        "revoked_at": None,
    }


def test_the_file_is_readable_by_its_owner_only(tmp_path: Path):
    AgentRegistry(tmp_path / "store" / "agents.json").create(
        "support-bot", Role.COLLABORATOR, TOKEN, created_by="guilherme", created_at="t"
    )

    mode = stat.S_IMODE(os.stat(tmp_path / "store" / "agents.json").st_mode)

    assert mode == 0o600


def test_created_agents_survive_a_restart(tmp_path: Path):
    path = tmp_path / "agents.json"
    AgentRegistry(path).create(
        "support-bot", Role.COLLABORATOR, TOKEN, created_by="guilherme", created_at="t"
    )

    registry = AgentRegistry(path)

    assert registry.authenticate(TOKEN).id == "support-bot"
    assert registry.get("support-bot").created_by == "guilherme"


def test_authentication_after_a_revocation(tmp_path: Path):
    registry = AgentRegistry(tmp_path / "agents.json")
    registry.create("support-bot", Role.COLLABORATOR, TOKEN, created_by="guilherme", created_at="t")

    assert registry.authenticate(TOKEN) == registry.authenticate(TOKEN)
    assert registry.authenticate("hc_" + "b" * 40) is None

    revoked = registry.revoke("support-bot", "2026-12-04T10:00:00-04:00")

    assert revoked.revoked_at == "2026-12-04T10:00:00-04:00"
    assert revoked.is_active is False
    assert registry.authenticate(TOKEN) is None
    assert registry.revoke("support-bot", "later") is None, "only what exists can be revoked"


def test_an_id_is_unique_while_its_agent_is_active(tmp_path: Path):
    registry = AgentRegistry(tmp_path / "agents.json")
    registry.create("support-bot", Role.COLLABORATOR, TOKEN, created_by="guilherme", created_at="t")

    with pytest.raises(ValueError, match="revoke it before creating it again"):
        registry.create(
            "support-bot", Role.COLLABORATOR, "hc_" + "c" * 40, created_by="atlas", created_at="t2"
        )

    registry.revoke("support-bot", "later")
    again = registry.create(
        "support-bot", Role.COLLABORATOR, "hc_" + "c" * 40, created_by="atlas", created_at="t2"
    )

    assert registry.all() == [again]
    assert registry.authenticate("hc_" + "c" * 40).id == "support-bot"


@pytest.mark.parametrize(
    "agent_id, token",
    [
        ("Support Bot", TOKEN),
        ("x", TOKEN),
        ("support-bot", "short"),
        ("support-bot", "has a space in it 12345"),
    ],
)
def test_an_invalid_id_or_token_is_refused(tmp_path: Path, agent_id: str, token: str):
    registry = AgentRegistry(tmp_path / "agents.json")

    with pytest.raises(ValueError):
        registry.create(agent_id, Role.COLLABORATOR, token, created_by="guilherme", created_at="t")
    assert not registry.path.exists(), "nothing was written"


@pytest.mark.parametrize("text", ["not json", "{}", '{"agents": [{"id": "x"}]}'])
def test_a_damaged_file_is_reported_instead_of_being_ignored(tmp_path: Path, text: str):
    path = tmp_path / "agents.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(StorageError, match="cannot read the file of created agents"):
        AgentRegistry(path)
