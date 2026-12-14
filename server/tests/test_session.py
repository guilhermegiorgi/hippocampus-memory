"""Tests for routing by session, when one agent runs two sessions on one project.

The scope tells apart sessions that work on different projects. These tests
cover what it cannot: two sessions of the same agent in the same project,
where a message meant for one was read, and marked read, by the other.
"""

from __future__ import annotations

import pytest

from hippocampus_memory.domain.errors import BadRequestError
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.rules.session import normalize_session, sessions_match
from hippocampus_memory.service import BrainService

COLLABORATOR_TOKEN = "collaborator-token-0123456789"

ONE = "/srv/acme"
OTHER = "/srv/beta"
AS_COLLABORATOR = {"Authorization": f"Bearer {COLLABORATOR_TOKEN}"}


def test_a_session_is_compared_exactly_and_names_none_when_empty():
    assert normalize_session("  tab-1 ") == "tab-1"
    assert normalize_session("") is None
    assert normalize_session(None) is None
    assert sessions_match("tab-1", "tab-1")
    assert not sessions_match("tab-1", "tab-2")
    # What is addressed to no session is for every session, and a reader
    # that declares none is shown everything, as before.
    assert sessions_match("tab-1", None)
    assert sessions_match(None, "tab-2")


def test_a_message_reaches_only_the_session_it_is_addressed_to(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.send_message(owner, collaborator.id, "For the first tab.", scope=ONE, session="tab-1")
    service.send_message(owner, collaborator.id, "For the second tab.", scope=ONE, session="tab-2")
    service.send_message(owner, collaborator.id, "For whoever is there.")

    first = service.list_inbox(collaborator, scope=ONE, session="tab-1")
    second = service.list_inbox(collaborator, scope=ONE, session="tab-2")

    assert [m["body"] for m in first["messages"]] == ["For the first tab.", "For whoever is there."]
    assert [m["body"] for m in first["other_sessions"]] == ["For the second tab."]
    assert [m["body"] for m in second["messages"]] == [
        "For the second tab.",
        "For whoever is there.",
    ]
    assert (first["session"], first["unread"], first["unread_here"]) == ("tab-1", 3, 2)


def test_a_connection_that_declares_no_session_sees_everything_as_before(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.send_message(owner, collaborator.id, "For the first tab.", session="tab-1")
    service.send_message(owner, collaborator.id, "For whoever is there.")

    listed = service.list_inbox(collaborator)

    assert len(listed["messages"]) == 2
    assert "other_sessions" not in listed
    assert "session" not in listed
    assert listed["messages"][0]["session"] == "tab-1"


def test_another_project_still_wins_over_the_session(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """A message about another project goes to `other_scopes`, whatever its session."""
    service.send_message(owner, collaborator.id, "Elsewhere.", scope=OTHER, session="tab-1")

    listed = service.list_inbox(collaborator, scope=ONE, session="tab-1")

    assert listed["messages"] == []
    assert [m["body"] for m in listed["other_scopes"]] == ["Elsewhere."]
    assert listed["other_sessions"] == []


def test_marking_everything_read_leaves_another_session_s_message_unread(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.send_message(owner, collaborator.id, "For the first tab.", session="tab-1")
    service.send_message(owner, collaborator.id, "For the second tab.", session="tab-2")

    marked = service.mark_messages_read(collaborator, scope=ONE, session="tab-1")

    assert len(marked["marked"]) == 1
    left = service.list_inbox(collaborator, session="tab-2")
    assert [m["body"] for m in left["messages"]] == ["For the second tab."]


def test_a_session_that_is_not_a_short_line_or_hides_a_secret_is_refused(
    service: BrainService, owner: Agent, collaborator: Agent
):
    with pytest.raises(BadRequestError):
        service.send_message(owner, collaborator.id, "Hi.", session="x" * 121)
    with pytest.raises(BadRequestError):
        service.send_message(owner, collaborator.id, "Hi.", session="one\ntwo")
    with pytest.raises(BadRequestError):
        service.send_message(
            owner, collaborator.id, "Hi.", session="ghp_0123456789abcdefghijklmnopqrstuvwxyz"
        )


def test_a_session_never_lets_an_agent_write_to_itself(service: BrainService, owner: Agent):
    """The session routes; it is not an identity."""
    with pytest.raises(BadRequestError):
        service.send_message(owner, owner.id, "Hi.", session="tab-2")


@pytest.mark.anyio
async def test_two_connections_on_one_token_and_project_each_get_their_own_messages(client):
    sent = await client.post(
        "/v1/inbox",
        json={"to": "support-bot", "body": "For tab one.", "scope": ONE, "session": "tab-1"},
    )
    assert sent.status_code == 201
    assert sent.json()["message"]["session"] == "tab-1"
    await client.post("/v1/inbox", json={"to": "support-bot", "body": "For everyone."})

    def as_session(label: str) -> dict[str, str]:
        return {**AS_COLLABORATOR, "X-Hippocampus-Scope": ONE, "X-Hippocampus-Session": label}

    one = (await client.get("/v1/inbox", headers=as_session("tab-1"))).json()
    two = (await client.get("/v1/inbox", headers=as_session("tab-2"))).json()
    plain = (await client.get("/v1/inbox", headers=AS_COLLABORATOR)).json()

    assert [m["body"] for m in one["messages"]] == ["For tab one.", "For everyone."]
    assert [m["body"] for m in two["messages"]] == ["For everyone."]
    assert [m["body"] for m in two["other_sessions"]] == ["For tab one."]
    assert (plain["session"], plain["other_sessions"], len(plain["messages"])) == (None, None, 2)

    await client.post("/v1/inbox/read", json={}, headers=as_session("tab-2"))
    still = (await client.get("/v1/inbox", headers=as_session("tab-1"))).json()
    assert [m["body"] for m in still["messages"]] == ["For tab one."]


@pytest.mark.anyio
async def test_the_feed_says_which_session_a_message_is_for(client):
    start = (await client.get("/v1/changes", headers=AS_COLLABORATOR)).json()["next_cursor"]
    await client.post(
        "/v1/inbox", json={"to": "support-bot", "body": "For tab one.", "session": "tab-1"}
    )

    changes = (
        await client.get("/v1/changes", params={"since": start}, headers=AS_COLLABORATOR)
    ).json()["changes"]

    message = next(change for change in changes if change["kind"] == "message")
    assert message["session"] == "tab-1"
    assert "For tab one." not in str(message)
