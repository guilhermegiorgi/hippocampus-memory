"""Tests for the MCP adapter, exercised through an in-memory MCP client."""

import json
from collections.abc import AsyncIterator

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from hippocampus_memory.api.identity import RequestIdentity, acting_as, declaring_session
from hippocampus_memory.api.mcp import describe_error
from hippocampus_memory.domain.errors import InvalidContentError
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.service import BrainService

pytestmark = pytest.mark.anyio

TOOLS = [
    "append_entry",
    "create_agent",
    "create_task",
    "delete_note",
    "find_notes",
    "forget_document",
    "get_backup_status",
    "get_context",
    "get_graph",
    "get_links",
    "get_presence",
    "get_project_context",
    "get_replay",
    "get_timeline",
    "graph_metrics",
    "handoff_task",
    "ingest_document",
    "lint",
    "list_agents",
    "list_changes",
    "list_documents",
    "list_inbox",
    "list_review",
    "list_tasks",
    "mark_messages_read",
    "read_note",
    "record_procedure",
    "resolve_review",
    "revoke_agent",
    "search_documents",
    "send_message",
    "set_handoff",
    "sync_backup",
    "update_state",
    "update_task",
    "write_note",
]


@pytest.fixture
async def mcp_client(service: BrainService) -> AsyncIterator[Client]:
    """An MCP client connected to the service, without a transport."""
    from hippocampus_memory.api.mcp import build_mcp

    async with Client(build_mcp(service, RequestIdentity(None))) as client:
        yield client


def payload(result) -> dict:
    """Return the JSON a tool returned."""
    return json.loads(result.content[0].text)


async def test_every_operation_is_exposed_as_a_tool(mcp_client: Client):
    tools = {tool.name: tool for tool in await mcp_client.list_tools()}

    assert sorted(tools) == TOOLS
    assert all(tool.description for tool in tools.values())
    assert tools["read_note"].annotations.read_only_hint is True
    assert tools["write_note"].annotations.read_only_hint is False
    assert tools["write_note"].annotations.destructive_hint is True
    assert tools["append_entry"].annotations.destructive_hint is False


async def test_a_tool_runs_as_the_agent_of_the_request(
    mcp_client: Client, owner: Agent, collaborator: Agent
):
    with acting_as(owner):
        written = await mcp_client.call_tool(
            "write_note",
            {"note_id": "acme", "note_type": "org", "body": "# Acme\n\nA client."},
        )
    with acting_as(collaborator):
        entry = await mcp_client.call_tool(
            "append_entry",
            {"target": "acme", "text": "Called to renew.", "source": "phone"},
        )
        context = await mcp_client.call_tool("get_context", {})

    assert payload(written)["note"]["author"] == "guilherme"
    assert payload(entry)["entry"] == "- 2026-12-03 14:05 Called to renew. (support-bot; phone)"
    assert payload(context)["stats"]["notes"] == 2


async def test_the_reading_tools(mcp_client: Client, owner: Agent):
    with acting_as(owner):
        await mcp_client.call_tool(
            "write_note",
            {
                "note_id": "acme",
                "note_type": "org",
                "body": "# Acme\n\nA client.",
                "aliases": ["Acme Corp"],
            },
        )
        await mcp_client.call_tool(
            "write_note",
            {
                "note_id": "renewal",
                "note_type": "workstream",
                "body": "# Renewal\n\nRenew with [[acme]].\n\n**State (2026-12-03):** Started.\n",
                "fields": {"status": "active"},
            },
        )
        await mcp_client.call_tool(
            "append_entry", {"target": "timeline", "text": "Started → [[renewal]]"}
        )

        found = await mcp_client.call_tool("find_notes", {"query": "client", "note_type": "org"})
        note = await mcp_client.call_tool("read_note", {"note_id": "acme"})
        links = await mcp_client.call_tool("get_links", {"note_id": "acme"})
        timeline = await mcp_client.call_tool(
            "get_timeline", {"date_from": "2026-12-01", "date_to": "2026-12-31"}
        )
        context = await mcp_client.call_tool("get_context", {"task": "renew the contract"})
        lint = await mcp_client.call_tool("lint", {})

    assert [hit["id"] for hit in payload(found)["hits"]] == ["acme"]
    assert payload(note)["title"] == "Acme"
    assert [item["id"] for item in payload(links)["incoming"]] == ["renewal"]
    assert payload(timeline)["count"] == 1
    assert payload(context)["task"]["workstream"]["id"] == "renewal"
    assert [item["id"] for item in payload(context)["active_workstreams"]] == ["renewal"]
    assert payload(lint)["issues"] == []


async def test_a_refused_write_becomes_a_tool_error_that_explains_how_to_fix_it(
    mcp_client: Client, owner: Agent
):
    with pytest.raises(ToolError) as exc:
        with acting_as(owner):
            await mcp_client.call_tool(
                "write_note",
                {"note_id": "Acme Corp", "note_type": "widget", "body": "No heading."},
            )

    message = str(exc.value)
    assert message.startswith("invalid_content: the write was rejected")
    for code in ("invalid-id", "unknown-type", "missing-title"):
        assert code in message


async def test_a_call_without_an_authenticated_agent_is_refused(mcp_client: Client):
    with pytest.raises(ToolError, match="unauthenticated"):
        await mcp_client.call_tool("lint", {})


async def test_the_handoff_can_be_written_through_mcp(mcp_client: Client, owner: Agent):
    with acting_as(owner):
        result = await mcp_client.call_tool("set_handoff", {"content": "## Goal\n\nContinue."})

    assert payload(result)["path"] == "handoff.md"


async def test_an_agent_can_admit_another_one_through_mcp(mcp_client: Client, curator: Agent):
    with acting_as(curator):
        created = await mcp_client.call_tool(
            "create_agent", {"agent_id": "helper", "role": "collaborator"}
        )
        listed = await mcp_client.call_tool("list_agents", {})

    assert payload(created)["token"].startswith("hc_")
    assert "helper" in [item["id"] for item in payload(listed)["agents"]]

    with pytest.raises(ToolError, match="permission_denied"):
        with acting_as(curator):
            await mcp_client.call_tool("create_agent", {"agent_id": "another", "role": "curator"})


def test_an_error_is_described_with_its_code_and_details():
    error = InvalidContentError("rejected", details=[{"code": "secret", "line": 3}])

    text = describe_error(error)

    assert text.startswith("invalid_content: rejected\n")
    assert '"code": "secret"' in text


async def test_an_agent_works_on_tasks_through_mcp(
    mcp_client: Client, service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(
        owner,
        "renewal",
        "workstream",
        "# Renewal with Acme\n\nRenew the contract.\n\n**State (2026-12-03):**\n\n- Started.\n",
        fields={"status": "active"},
    )
    with acting_as(owner):
        created = await mcp_client.call_tool(
            "create_task",
            {
                "task_id": "sign",
                "title": "Sign the contract",
                "body": "For the renewal.",
                "workstream": "renewal",
            },
        )
    with acting_as(collaborator):
        listed = await mcp_client.call_tool("list_tasks", {"workstream": "renewal"})
        taken = await mcp_client.call_tool("update_task", {"task_id": "sign", "status": "doing"})
        # A task is finished only with a note that says what was done.
        with pytest.raises(ToolError, match="bad_request: a task is not marked 'done' without"):
            await mcp_client.call_tool("update_task", {"task_id": "sign", "status": "done"})
        handed = await mcp_client.call_tool(
            "handoff_task",
            {"task_id": "sign", "to": "guilherme", "done": "Draft written.", "next": "Review."},
        )
        context = await mcp_client.call_tool("get_context", {"task": "sign"})

    assert payload(created)["task"]["status"] == "open"
    assert [task["id"] for task in payload(listed)["tasks"]] == ["sign"]
    assert payload(taken)["task"]["assignee"] == "support-bot"
    assert payload(handed)["handoff"]["to"] == "guilherme"
    assert payload(context)["agent"] == {"id": "support-bot", "role": "collaborator"}
    assert payload(context)["task"]["task"]["id"] == "sign"

    # Once the task is in other hands, the agent that handed it over lets it be.
    with pytest.raises(ToolError, match="permission_denied"):
        with acting_as(collaborator):
            await mcp_client.call_tool("update_task", {"task_id": "sign", "status": "doing"})


async def test_the_backup_status_is_available_through_mcp_without_a_remote(
    mcp_client: Client, owner: Agent
):
    with acting_as(owner):
        status = await mcp_client.call_tool("get_backup_status", {})

        assert payload(status)["state"] == "off"
        with pytest.raises(ToolError, match="bad_request: no backup remote is configured"):
            await mcp_client.call_tool("sync_backup", {})


async def test_the_recording_tools(mcp_client: Client, collaborator: Agent):
    steps = [
        {"action": "open", "target": "https://panel.example.com/"},
        {"action": "type", "target": "the Password field", "variable": "password"},
    ]

    with acting_as(collaborator):
        recorded = await mcp_client.call_tool(
            "record_procedure",
            {"procedure_id": "panel-login", "title": "Sign in", "steps": steps, "stable": True},
        )
        replay = await mcp_client.call_tool("get_replay", {"procedure_id": "panel-login"})

    assert payload(recorded)["variables"] == ["password"]
    assert payload(replay)["steps"][1]["variable"] == "password"


async def test_the_tools_send_list_and_mark(mcp_client: Client, owner: Agent, collaborator: Agent):
    with acting_as(owner):
        sent = await mcp_client.call_tool(
            "send_message", {"to": "support-bot", "body": "Urgent: stop the job."}
        )
    message_id = payload(sent)["message"]["id"]

    with acting_as(collaborator):
        inbox = await mcp_client.call_tool("list_inbox", {})
        marked = await mcp_client.call_tool("mark_messages_read", {"ids": [message_id]})
        after = await mcp_client.call_tool("list_inbox", {})

    assert payload(inbox)["messages"][0]["body"] == "Urgent: stop the job."
    assert payload(marked) == {"marked": [message_id], "unread": 0}
    assert payload(after)["count"] == 0

    with pytest.raises(ToolError, match="not_found"):
        with acting_as(owner):
            await mcp_client.call_tool("send_message", {"to": "ghost", "body": "Hi."})


async def test_a_message_reaches_one_session_through_the_mcp_tools(
    mcp_client: Client, owner: Agent, collaborator: Agent
):
    with acting_as(owner):
        await mcp_client.call_tool(
            "send_message", {"to": "support-bot", "body": "For tab one.", "session": "tab-1"}
        )

    with acting_as(collaborator), declaring_session("tab-2"):
        other = payload(await mcp_client.call_tool("list_inbox", {}))
        await mcp_client.call_tool("mark_messages_read", {})
    with acting_as(collaborator), declaring_session("tab-1"):
        mine = payload(await mcp_client.call_tool("list_inbox", {}))

    assert other["messages"] == []
    assert [m["body"] for m in other["other_sessions"]] == ["For tab one."]
    assert [m["body"] for m in mine["messages"]] == ["For tab one."]


async def test_notes_and_tasks_take_a_persona_through_the_mcp_tools(
    mcp_client: Client, service: BrainService, owner: Agent
):
    service.write_note(
        owner, "pricing", "decision", "# Pricing\n\nFixed.", fields={"persona": "marketing"}
    )
    service.write_note(owner, "budget", "decision", "# Pricing of the budget\n\nYearly.")
    with acting_as(owner):
        created = await mcp_client.call_tool(
            "create_task", {"task_id": "ads", "title": "Post the ads", "persona": "marketing"}
        )
        found = await mcp_client.call_tool(
            "find_notes", {"query": "pricing", "persona": "marketing"}
        )
        changed = await mcp_client.call_tool("update_task", {"task_id": "ads", "persona": ""})
        listed = await mcp_client.call_tool("list_tasks", {"persona": "marketing"})

    assert payload(created)["task"]["persona"] == "marketing"
    assert [hit["id"] for hit in payload(found)["hits"]] == ["pricing"]
    assert payload(changed)["task"]["persona"] is None
    assert payload(listed)["tasks"] == [], "a task without a persona is not listed under one"


async def test_the_mcp_tools_take_the_persona_the_connection_declared(mcp_client, collaborator):
    """The same header serves REST and MCP: one middleware reads it for both.

    A pane that declares its role once writes notes and tasks under it without
    repeating it, and what the call says still wins.
    """
    from hippocampus_memory.api.identity import declaring_persona

    with acting_as(collaborator), declaring_persona("architecture"):
        written = await mcp_client.call_tool(
            "write_note",
            {"note_id": "cache", "note_type": "fact", "body": "# Cache\n\nIt is warm."},
        )
        created = await mcp_client.call_tool(
            "create_task", {"task_id": "warm-it", "title": "Warm the cache"}
        )
        named = await mcp_client.call_tool(
            "create_task", {"task_id": "cool-it", "title": "Cool it", "persona": "infrastructure"}
        )

    assert json.loads(written.content[0].text)["note"]["frontmatter"]["persona"] == ("architecture")
    assert json.loads(created.content[0].text)["task"]["persona"] == "architecture"
    assert json.loads(named.content[0].text)["task"]["persona"] == "infrastructure"

async def test_mcp_can_read_compact_project_context(mcp_client, owner):
    with acting_as(owner):
        await mcp_client.call_tool(
            "write_note",
            {
                "note_id": "dispatch",
                "note_type": "project",
                "body": "# Dispatch\n\nTrack freight.",
            },
        )
        response = await mcp_client.call_tool("get_project_context", {"project_id": "dispatch"})
    result = payload(response)
    assert result["project"]["id"] == "dispatch"
    assert result["open_tasks"] == []
    tools = {tool.name: tool for tool in await mcp_client.list_tools()}
    assert tools["get_project_context"].annotations.read_only_hint is True
