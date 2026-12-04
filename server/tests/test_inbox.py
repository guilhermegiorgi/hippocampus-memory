"""Tests for the inbox: direct messages between agents, kept out of the base."""

import datetime as dt
import json
from pathlib import Path

import pytest

from hippocampus_memory.config import Settings
from hippocampus_memory.domain.errors import (
    BadRequestError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.service import BrainService
from hippocampus_memory.service import inbox as inbox_module
from hippocampus_memory.storage.inbox import InboxStore

NOW = dt.datetime(2026, 12, 3, 18, 5, tzinfo=dt.UTC)
OWNER_TOKEN = "owner-token-0123456789abcdef"
COLLABORATOR_TOKEN = "collaborator-token-0123456789"
AS_COLLABORATOR = {"Authorization": f"Bearer {COLLABORATOR_TOKEN}"}


# -- Service ---------------------------------------------------------------------


def test_an_agent_sends_a_message_and_the_recipient_reads_it(
    service: BrainService, owner: Agent, collaborator: Agent
):
    sent = service.send_message(owner, "support-bot", "Stop the import, the file is wrong.")

    message = sent["message"]
    assert message["id"].startswith("msg-")
    assert message["from"] == "guilherme"
    assert message["to"] == "support-bot"
    assert message["created_at"] == "2026-12-03T14:05:00-04:00"
    assert message["read"] is False

    inbox = service.list_inbox(collaborator)
    assert inbox["count"] == 1
    assert inbox["unread"] == 1
    assert inbox["messages"][0] == message


def test_an_agent_reads_only_its_own_inbox(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.send_message(owner, "support-bot", "For you.")

    assert service.list_inbox(owner, "all")["messages"] == []
    assert service.mark_messages_read(owner)["marked"] == []
    assert service.list_inbox(collaborator)["unread"] == 1


def test_marking_as_read_takes_the_message_out_of_the_unread_list(
    service: BrainService, owner: Agent, collaborator: Agent
):
    first = service.send_message(owner, "support-bot", "One.")["message"]["id"]
    service.send_message(owner, "support-bot", "Two.")

    marked = service.mark_messages_read(collaborator, [first])

    assert marked == {"marked": [first], "unread": 1}
    assert [m["body"] for m in service.list_inbox(collaborator)["messages"]] == ["Two."]
    everything = service.list_inbox(collaborator, "all")["messages"]
    assert [(m["body"], m["read"]) for m in everything] == [("One.", True), ("Two.", False)]
    assert everything[0]["read_at"] == "2026-12-03T14:05:00-04:00"
    # Without ids, everything unread is marked.
    assert service.mark_messages_read(collaborator)["unread"] == 0


def test_a_message_that_is_not_in_the_inbox_is_refused(
    service: BrainService, owner: Agent, collaborator: Agent
):
    sent = service.send_message(owner, "support-bot", "For you.")["message"]["id"]

    with pytest.raises(NotFoundError, match="no message"):
        service.mark_messages_read(owner, [sent])
    with pytest.raises(NotFoundError, match="no message"):
        service.mark_messages_read(collaborator, ["msg-000000000000"])
    assert service.list_inbox(collaborator)["unread"] == 1


def test_the_recipient_must_be_another_active_agent(
    service: BrainService, owner: Agent, collaborator: Agent
):
    with pytest.raises(BadRequestError, match="itself"):
        service.send_message(owner, "guilherme", "Note to self.")
    with pytest.raises(NotFoundError, match="no active agent"):
        service.send_message(owner, "ghost", "Anyone there?")

    service.create_agent(owner, "helper", "collaborator")
    service.send_message(collaborator, "helper", "Hello.")
    service.revoke_agent(owner, "helper")
    with pytest.raises(NotFoundError, match="no active agent"):
        service.send_message(collaborator, "helper", "Still there?")


def test_an_empty_or_long_message_or_one_with_a_credential_is_refused(
    service: BrainService, owner: Agent
):
    with pytest.raises(BadRequestError, match="empty"):
        service.send_message(owner, "support-bot", "   ")
    with pytest.raises(BadRequestError, match="limit"):
        service.send_message(owner, "support-bot", "x" * (inbox_module.MAX_MESSAGE_CHARACTERS + 1))
    with pytest.raises(InvalidContentError, match="credential") as caught:
        service.send_message(owner, "support-bot", "use api_key: abc123def456 now")
    assert caught.value.details == [{"pattern": "api_key-assignment", "line": 1}]
    assert "abc123def456" not in json.dumps(caught.value.to_dict())
    # The same words without a value go through: a message may say where a credential is kept.
    service.send_message(owner, "support-bot", "The token is in the vault, item Acme.")


def test_one_agent_cannot_flood_another(
    service: BrainService, owner: Agent, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(inbox_module, "MAX_UNREAD", 2)
    service.send_message(owner, "support-bot", "One.")
    service.send_message(owner, "support-bot", "Two.")

    with pytest.raises(BadRequestError, match="2 unread messages"):
        service.send_message(owner, "support-bot", "Three.")


def test_read_messages_are_dropped_after_a_while(
    service: BrainService, owner: Agent, collaborator: Agent
):
    old = service.send_message(owner, "support-bot", "Old.")["message"]["id"]
    service.mark_messages_read(collaborator, [old])
    service.clock = FixedClock(NOW + dt.timedelta(days=31))

    service.send_message(owner, "support-bot", "New.")

    assert [m["body"] for m in service.list_inbox(collaborator, "all")["messages"]] == ["New."]


# -- Outside the base --------------------------------------------------------------


def test_a_message_is_not_a_note_and_stays_out_of_the_graph_the_lint_and_the_base(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    before_graph = service.get_graph()
    before_metrics = service.graph_metrics()
    before_lint = service.lint()
    before_stats = service.index.stats()
    before_files = sorted(p.name for p in service.base.root.rglob("*") if ".git" not in p.parts)
    before_timeline = service.get_timeline(None, None, None, 100)

    service.send_message(owner, "support-bot", "About [[acme]] and [[nowhere]]: look.")

    assert service.get_graph() == before_graph
    assert service.graph_metrics() == before_metrics
    assert service.lint() == before_lint
    assert service.index.stats() == before_stats
    assert service.get_links("acme")["incoming"] == []
    assert service.find_notes("nowhere", None, 20)["hits"] == []
    assert service.get_timeline(None, None, None, 100) == before_timeline
    # The service writes no file into the base; the file of messages lives in the data folder.
    after_files = sorted(p.name for p in service.base.root.rglob("*") if ".git" not in p.parts)
    assert [n for n in after_files if n not in before_files] == ["inbox.json"]
    assert not (service.base.root / "inbox.json").exists()


def test_messages_are_kept_in_a_file_outside_the_notes_and_survive_a_restart(
    tmp_path: Path,
):
    path = tmp_path / "state" / "inbox.json"
    store = InboxStore(path)
    now = NOW
    store.add(
        "a", "b", "Hello.", created_at=now.isoformat(), max_unread=10, keep_read_days=30, now=now
    )

    assert path.stat().st_mode & 0o777 == 0o600
    again = InboxStore(path)
    assert [m.body for m in again.for_recipient("b")] == ["Hello."]
    assert InboxStore(None).for_recipient("b") == []


def test_a_damaged_file_is_reported(tmp_path: Path):
    from hippocampus_memory.domain.errors import StorageError

    path = tmp_path / "inbox.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(StorageError, match="inbox file"):
        InboxStore(path)


def test_the_file_of_messages_has_a_default_place_and_can_be_moved():
    default = Settings.from_env({"HIPPOCAMPUS_DATA_DIR": "/var/cache/brain"})
    moved = Settings.from_env({"HIPPOCAMPUS_INBOX_STORE": "/data/inbox.json"})

    assert default.inbox_store_path == Path("/var/cache/brain/inbox.json")
    assert moved.inbox_store_path == Path("/data/inbox.json")


def test_the_context_tells_how_many_messages_wait(
    service: BrainService, owner: Agent, collaborator: Agent
):
    assert service.get_context(agent=collaborator)["inbox_unread"] == 0
    service.send_message(owner, "support-bot", "Look.")

    assert service.get_context(agent=collaborator)["inbox_unread"] == 1
    assert service.get_context(agent=owner)["inbox_unread"] == 0


def test_the_owner_sees_every_inbox_without_marking_anything(
    service: BrainService, owner: Agent, collaborator: Agent
):
    first = service.send_message(owner, "support-bot", "One.")["message"]["id"]
    service.send_message(owner, "support-bot", "Two.")
    service.send_message(collaborator, "guilherme", "Three.")
    service.send_message(collaborator, "guilherme", "Four.")
    service.mark_messages_read(collaborator, [first])

    seen = service.list_all_inboxes(owner)

    assert [m["body"] for m in seen["messages"]] == ["Two.", "Three.", "Four."]
    assert seen["count"] == 3
    assert seen["truncated"] is False
    # The agent with the most unread comes first.
    assert seen["agents"] == [
        {
            "agent": "guilherme",
            "unread": 2,
            "oldest_unread_at": "2026-12-03T14:05:00-04:00",
            "last_read_at": None,
        },
        {
            "agent": "support-bot",
            "unread": 1,
            "oldest_unread_at": "2026-12-03T14:05:00-04:00",
            "last_read_at": "2026-12-03T14:05:00-04:00",
        },
    ]
    # Reading every inbox marks nothing, not even the owner's own messages.
    assert service.list_inbox(collaborator)["unread"] == 1
    assert service.list_inbox(owner)["unread"] == 2


def test_the_owner_filters_every_inbox_by_status_agent_and_limit(
    service: BrainService, owner: Agent, collaborator: Agent
):
    first = service.send_message(owner, "support-bot", "One.")["message"]["id"]
    service.send_message(owner, "support-bot", "Two.")
    service.send_message(collaborator, "guilherme", "Three.")
    service.mark_messages_read(collaborator, [first])

    everything = service.list_all_inboxes(owner, "all", to="support-bot")
    assert [(m["body"], m["read"]) for m in everything["messages"]] == [
        ("One.", True),
        ("Two.", False),
    ]
    assert [line["agent"] for line in everything["agents"]] == ["support-bot"]

    first_page = service.list_all_inboxes(owner, "all", limit=1)
    assert [m["body"] for m in first_page["messages"]] == ["One."]
    assert first_page["truncated"] is True

    assert service.list_all_inboxes(owner, to="nobody") == {
        "messages": [],
        "count": 0,
        "agents": [],
        "truncated": False,
    }
    with pytest.raises(BadRequestError, match="invalid status"):
        service.list_all_inboxes(owner, "sent")
    with pytest.raises(BadRequestError, match="limit"):
        service.list_all_inboxes(owner, limit=0)


def test_only_the_owner_reads_every_inbox(
    service: BrainService, owner: Agent, curator: Agent, collaborator: Agent
):
    service.send_message(owner, "support-bot", "For you.")

    for agent in (curator, collaborator):
        with pytest.raises(PermissionDeniedError, match="only the owner"):
            service.list_all_inboxes(agent)
    assert service.list_inbox(collaborator)["unread"] == 1


def test_the_session_scope_does_not_hide_messages_from_the_owner(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.send_message(owner, "support-bot", "About the shop.", scope="/repos/shop")
    service.send_message(owner, "support-bot", "About the site.", scope="/repos/site")

    seen = service.list_all_inboxes(owner)

    assert [m["scope"] for m in seen["messages"]] == ["/repos/shop", "/repos/site"]


# -- REST ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_rest_routes_send_list_and_mark(client):
    sent = await client.post("/v1/inbox", json={"to": "support-bot", "body": "Check the job."})
    assert sent.status_code == 201
    message_id = sent.json()["message"]["id"]
    assert sent.json()["message"]["from"] == "guilherme"

    # The recipient sees it; the sender does not see it in its own inbox.
    mine = await client.get("/v1/inbox")
    assert mine.json()["messages"] == []
    theirs = await client.get("/v1/inbox", headers=AS_COLLABORATOR)
    assert theirs.status_code == 200
    assert [m["id"] for m in theirs.json()["messages"]] == [message_id]
    assert theirs.json()["unread"] == 1

    marked = await client.post(
        "/v1/inbox/read", json={"ids": [message_id]}, headers=AS_COLLABORATOR
    )
    assert marked.json() == {"marked": [message_id], "unread": 0}
    assert (await client.get("/v1/inbox", headers=AS_COLLABORATOR)).json()["count"] == 0
    everything = await client.get("/v1/inbox", params={"status": "all"}, headers=AS_COLLABORATOR)
    assert everything.json()["messages"][0]["read"] is True


@pytest.mark.anyio
async def test_the_rest_routes_refuse_what_is_wrong(client):
    unknown = await client.post("/v1/inbox", json={"to": "ghost", "body": "Hi."})
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"

    secret = await client.post(
        "/v1/inbox", json={"to": "support-bot", "body": "password: hunter2hunter2"}
    )
    assert secret.status_code == 422

    bad_status = await client.get("/v1/inbox", params={"status": "sent"})
    assert bad_status.status_code == 400

    other_message = await client.post("/v1/inbox/read", json={"ids": ["msg-000000000000"]})
    assert other_message.status_code == 404

    no_token = await client.get("/v1/inbox", headers={"Authorization": ""})
    assert no_token.status_code == 401


@pytest.mark.anyio
async def test_the_message_does_not_reach_the_graph_over_rest(client):
    before = (await client.get("/v1/graph")).json()
    await client.post("/v1/inbox", json={"to": "support-bot", "body": "See [[index]]."})

    assert (await client.get("/v1/graph")).json() == before
    metrics = (await client.get("/v1/graph/metrics")).json()
    assert metrics == (await client.get("/v1/graph/metrics")).json()
    assert (await client.get("/v1/notes/index/links")).json()["incoming"] == []


@pytest.mark.anyio
async def test_the_rest_route_shows_every_inbox_to_the_owner_only(client):
    sent = await client.post("/v1/inbox", json={"to": "support-bot", "body": "Check the job."})
    message_id = sent.json()["message"]["id"]

    seen = await client.get("/v1/inbox/all")
    assert seen.status_code == 200
    assert [m["id"] for m in seen.json()["messages"]] == [message_id]
    assert seen.json()["agents"][0]["agent"] == "support-bot"
    assert seen.json()["agents"][0]["unread"] == 1
    assert seen.json()["truncated"] is False

    narrowed = await client.get("/v1/inbox/all", params={"to": "guilherme", "status": "all"})
    assert narrowed.json()["messages"] == []

    refused = await client.get("/v1/inbox/all", headers=AS_COLLABORATOR)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"

    # The owner looking marks nothing for the recipient.
    theirs = await client.get("/v1/inbox", headers=AS_COLLABORATOR)
    assert theirs.json()["unread"] == 1
