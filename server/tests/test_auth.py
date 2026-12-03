"""Tests for agents, roles and permissions."""

from pathlib import Path

import pytest

from hippocampus_memory.domain.notes import Note
from hippocampus_memory.rules.auth import (
    Agent,
    CombinedTokenStore,
    Permissions,
    Role,
    StaticTokenStore,
)

TOKEN = "a-token-long-enough"
RECORDS = [
    {"agent": "guilherme", "role": "owner", "token": "owner-token-0123456789"},
    {"agent": "atlas", "role": "CURATOR", "token": "curator-token-0123456"},
    {"agent": "support-bot", "role": "collaborator", "token": TOKEN},
]


def note_written_by(author: str) -> Note:
    return Note(
        id="acme",
        relative_path="entities/orgs/acme.md",
        path=Path("acme.md"),
        frontmatter={"type": "org", "author": author},
        body="# Acme\n",
        raw="",
    )


def test_agents_can_be_declared_as_a_list():
    store = StaticTokenStore.from_config(RECORDS)

    assert len(store) == 3
    assert store.authenticate("owner-token-0123456789") == Agent("guilherme", Role.OWNER)
    assert store.authenticate("curator-token-0123456") == Agent("atlas", Role.CURATOR)
    assert store.authenticate(TOKEN) == Agent("support-bot", Role.COLLABORATOR)


def test_agents_can_be_declared_as_a_mapping():
    store = StaticTokenStore.from_config({"support-bot": {"role": "collaborator", "token": TOKEN}})

    assert store.authenticate(TOKEN) == Agent("support-bot", Role.COLLABORATOR)


def test_an_unknown_token_has_no_agent():
    assert StaticTokenStore.from_config(RECORDS).authenticate("no-such-token-000000") is None


def test_a_token_of_another_agent_does_not_match():
    store = StaticTokenStore.from_config(RECORDS)

    assert store.authenticate("owner-token-012345678") is None


def test_the_agent_is_serialized_with_its_role():
    assert Agent("atlas", Role.CURATOR).to_dict() == {"id": "atlas", "role": "curator"}


@pytest.mark.parametrize(
    "record",
    [
        {"agent": "bot", "role": "admin", "token": TOKEN},
        {"agent": "bot", "role": "owner", "token": "too-short"},
        {"agent": "bot", "role": "owner", "token": "has a space in it 12345"},
        {"agent": "Bot", "role": "owner", "token": TOKEN},
        {"agent": "b", "role": "owner", "token": TOKEN},
    ],
)
def test_an_invalid_declaration_is_refused(record: dict):
    with pytest.raises(ValueError):
        StaticTokenStore.from_config([record])


def test_a_declaration_of_another_shape_is_refused():
    with pytest.raises(ValueError, match="list or a mapping"):
        StaticTokenStore.from_config("support-bot")


def test_every_role_may_read_append_and_write_the_handoff():
    for role in Role:
        agent = Agent("some-agent", role)

        assert Permissions.may_create_note(agent) is True
        assert Permissions.may_append_entry(agent) is True
        assert Permissions.may_set_handoff(agent) is True


def test_a_collaborator_replaces_only_its_own_notes():
    agent = Agent("support-bot", Role.COLLABORATOR)

    assert Permissions.may_replace_note(agent, note_written_by("support-bot")) is True
    assert Permissions.may_replace_note(agent, note_written_by("atlas")) is False
    assert Permissions.may_move_note(agent) is False
    assert Permissions.may_close(agent) is False


@pytest.mark.parametrize("role", [Role.OWNER, Role.CURATOR])
def test_the_owner_and_the_curator_may_do_everything(role: Role):
    agent = Agent("some-agent", role)

    assert Permissions.may_replace_note(agent, note_written_by("someone-else")) is True
    assert Permissions.may_move_note(agent) is True
    assert Permissions.may_close(agent) is True


def test_the_declared_agents_can_be_listed_without_their_tokens():
    store = StaticTokenStore.from_config(RECORDS)

    assert sorted(store.agents(), key=lambda agent: agent.id) == sorted(
        [
            Agent("guilherme", Role.OWNER),
            Agent("atlas", Role.CURATOR),
            Agent("support-bot", Role.COLLABORATOR),
        ],
        key=lambda agent: agent.id,
    )


def test_a_token_is_looked_up_in_every_store():
    first = StaticTokenStore.from_config([RECORDS[0]])
    second = StaticTokenStore.from_config([RECORDS[2]])
    combined = CombinedTokenStore(first, second)

    assert combined.authenticate("owner-token-0123456789") == Agent("guilherme", Role.OWNER)
    assert combined.authenticate(TOKEN) == Agent("support-bot", Role.COLLABORATOR)
    assert combined.authenticate("curator-token-0123456") is None


@pytest.mark.parametrize(
    "role, may_create",
    [
        (Role.OWNER, [Role.CURATOR, Role.COLLABORATOR]),
        (Role.CURATOR, [Role.COLLABORATOR]),
        (Role.COLLABORATOR, []),
    ],
)
def test_an_agent_creates_only_roles_lower_than_its_own(role: Role, may_create: list[Role]):
    """The owner role is never granted through the service, not even by an owner."""
    agent = Agent("some-agent", role)

    for new_role in Role:
        assert Permissions.may_create_agent(agent, new_role) is (new_role in may_create)


@pytest.mark.parametrize(
    "role, may_revoke",
    [
        (Role.OWNER, [Role.CURATOR, Role.COLLABORATOR]),
        (Role.CURATOR, [Role.COLLABORATOR]),
        (Role.COLLABORATOR, []),
    ],
)
def test_an_agent_revokes_only_roles_lower_than_its_own(role: Role, may_revoke: list[Role]):
    agent = Agent("some-agent", role)

    for target_role in Role:
        target = Agent("another-agent", target_role)
        assert Permissions.may_revoke_agent(agent, target) is (target_role in may_revoke)
    assert Permissions.may_revoke_agent(agent, agent) is False
