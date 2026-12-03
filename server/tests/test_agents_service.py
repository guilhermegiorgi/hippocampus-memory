"""Tests for admitting agents through the service."""

import pytest

from hippocampus_memory.domain.errors import (
    ConflictError,
    HippocampusError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.identity import Agent, Role
from hippocampus_memory.service import BrainService

ACME = "# Acme\n\nA client."


def test_the_owner_admits_a_collaborator_and_its_token_works_at_once(
    service: BrainService, owner: Agent
):
    created = service.create_agent(owner, "helper", "collaborator")

    assert created["token"].startswith("hc_")
    assert created["agent"] == {
        "id": "helper",
        "role": "collaborator",
        "source": "service",
        "created_by": "guilherme",
        "created_at": "2026-12-03T14:05:00-04:00",
        "revoked_at": None,
    }
    helper = service.agents.authenticate(created["token"])
    assert helper == Agent("helper", Role.COLLABORATOR)

    service.write_note(owner, "acme", "org", ACME)

    assert service.append_entry(helper, "acme", "Called.")["entry"] == (
        "- 2026-12-03 14:05 Called. (helper)"
    )


def test_an_agent_creates_only_roles_lower_than_its_own(
    service: BrainService, owner: Agent, curator: Agent, collaborator: Agent
):
    # The top role is granted by the configuration alone, even for the owner.
    with pytest.raises(PermissionDeniedError, match="owner role is not granted"):
        service.create_agent(owner, "co-owner", "owner")
    assert service.create_agent(owner, "other-curator", "curator")["agent"]["role"] == "curator"
    assert service.create_agent(curator, "helper", "collaborator")["agent"]["role"] == (
        "collaborator"
    )
    with pytest.raises(
        PermissionDeniedError, match="a curator may not create an agent with the role curator"
    ):
        service.create_agent(curator, "another-curator", "curator")
    with pytest.raises(PermissionDeniedError, match="a collaborator may not create an agent"):
        service.create_agent(collaborator, "friend", "collaborator")


def test_invalid_input_and_existing_ids_are_refused(service: BrainService, owner: Agent):
    cases = [
        ("Bad Id", "collaborator", "bad_request"),
        ("x", "collaborator", "bad_request"),
        ("helper", "admin", "bad_request"),
        ("guilherme", "collaborator", "conflict"),
    ]
    for agent_id, role, code in cases:
        with pytest.raises(HippocampusError) as exc:
            service.create_agent(owner, agent_id, role)
        assert exc.value.code == code

    service.create_agent(owner, "helper", "collaborator")
    with pytest.raises(HippocampusError) as exc:
        service.create_agent(owner, "helper", "collaborator")
    assert exc.value.code == "conflict"


def test_listing_shows_where_each_agent_comes_from_and_never_a_token(
    service: BrainService, owner: Agent
):
    token = service.create_agent(owner, "helper", "collaborator")["token"]

    listing = service.list_agents()["agents"]

    assert [(item["id"], item["source"]) for item in listing] == [
        ("guilherme", "configuration"),
        ("support-bot", "configuration"),
        ("helper", "service"),
    ]
    assert listing[0] == {"id": "guilherme", "role": "owner", "source": "configuration"}
    assert token not in str(listing)


def test_revocation(service: BrainService, owner: Agent, curator: Agent, collaborator: Agent):
    helper_token = service.create_agent(curator, "helper", "collaborator")["token"]
    helper = service.agents.authenticate(helper_token)
    service.create_agent(owner, "other-curator", "curator")

    with pytest.raises(PermissionDeniedError, match="may not revoke itself"):
        service.revoke_agent(helper, "helper")
    with pytest.raises(PermissionDeniedError, match="a collaborator may not revoke an agent"):
        service.revoke_agent(collaborator, "helper")
    with pytest.raises(
        PermissionDeniedError, match="a curator may not revoke an agent with the role curator"
    ):
        service.revoke_agent(curator, "other-curator")
    with pytest.raises(ConflictError, match="declared in the configuration"):
        service.revoke_agent(owner, "support-bot")
    with pytest.raises(NotFoundError):
        service.revoke_agent(owner, "nobody")

    revoked = service.revoke_agent(curator, "helper")["agent"]

    assert revoked["revoked_at"] == "2026-12-03T14:05:00-04:00"
    assert service.agents.authenticate(helper_token) is None
    with pytest.raises(ConflictError, match="already revoked"):
        service.revoke_agent(curator, "helper")

    kept = [item for item in service.list_agents()["agents"] if item["id"] == "helper"]
    assert kept[0]["revoked_at"] == "2026-12-03T14:05:00-04:00"

    # An agent that lost its token is created again under the same id.
    again = service.create_agent(curator, "helper", "collaborator")["token"]
    assert service.agents.authenticate(again).id == "helper"


def test_an_issued_token_never_enters_a_note(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", ACME)
    token = service.create_agent(owner, "helper", "collaborator")["token"]

    with pytest.raises(InvalidContentError) as exc:
        service.append_entry(owner, "acme", f"Give this to the helper: {token}")

    assert "secret" in [issue["code"] for issue in exc.value.details]


def test_created_agents_are_not_notes_of_the_base(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", ACME)
    service.create_agent(owner, "helper", "collaborator")

    assert service.stats()["notes"] == 2, "only the index and the note"
    assert service.lint()["issues"] == []
