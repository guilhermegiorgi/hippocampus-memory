"""Tests for the REST adapter and for authentication."""

import asyncio

import pytest

pytestmark = pytest.mark.anyio

OWNER_TOKEN = "owner-token-0123456789abcdef"
COLLABORATOR_TOKEN = "collaborator-token-0123456789"

NO_TOKEN = {"Authorization": ""}
AS_COLLABORATOR = {"Authorization": f"Bearer {COLLABORATOR_TOKEN}"}
ACME = {"type": "org", "body": "# Acme\n\nA client."}
MCP_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test-client", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


async def test_the_root_path_names_the_service_without_a_token(client):
    """A platform probes the root path to tell whether the service is up."""
    response = await client.get("/", headers=NO_TOKEN)

    assert response.status_code == 200
    assert response.json()["service"] == "Hippocampus Memory"
    assert response.json()["health"] == "/health"
    # Everything else still asks for the token.
    assert (await client.get("/docs", headers=NO_TOKEN)).status_code == 401


async def test_health_answers_without_a_token(client):
    response = await client.get("/health", headers=NO_TOKEN)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["notes"] == 1


@pytest.mark.parametrize("headers", [NO_TOKEN, {"Authorization": "Bearer unknown-token-00000"}])
async def test_a_request_without_a_valid_token_is_refused(client, headers):
    response = await client.get("/v1/context", headers=headers)

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "unauthenticated",
            "message": "Missing or invalid bearer token.",
        }
    }
    assert response.headers["www-authenticate"].startswith("Bearer")


async def test_the_token_decides_who_the_agent_is(client):
    await client.put("/v1/notes/acme", json=ACME)

    response = await client.post(
        "/v1/entries", headers=AS_COLLABORATOR, json={"target": "acme", "text": "Called."}
    )

    assert response.status_code == 201
    assert response.json()["entry"] == "- 2026-12-03 14:05 Called. (support-bot)"


async def test_every_rest_operation_answers(client):
    written = await client.put("/v1/notes/acme", json={**ACME, "aliases": ["Acme Corp"]})
    assert written.status_code == 200
    assert written.json()["note"] == {
        **written.json()["note"],
        "id": "acme",
        "type": "org",
        "path": "entities/orgs/acme.md",
        "title": "Acme",
        "author": "guilherme",
        "aliases": ["Acme Corp"],
        "links": [],
    }
    assert written.json()["commit"]

    assert (await client.get("/v1/notes/acme")).json()["body"].strip() == ACME["body"]

    searched = await client.get("/v1/notes/search", params={"q": "client", "type": "org"})
    assert [hit["id"] for hit in searched.json()["hits"]] == ["acme"]
    assert searched.json()["hits"][0]["snippet"]

    entry = await client.post(
        "/v1/entries", json={"target": "timeline", "text": "Started → [[acme]]"}
    )
    assert entry.status_code == 201
    assert entry.json()["path"] == "timeline/daily/2026-12-03.md"

    links = await client.get("/v1/notes/acme/links")
    assert [item["id"] for item in links.json()["incoming"]] == ["2026-12-03"]

    timeline = await client.get("/v1/timeline", params={"from": "2026-12-01"})
    assert timeline.json() == {
        "from": "2026-12-01",
        "to": "2026-12-03",
        "about": None,
        "days": [
            {
                "date": "2026-12-03",
                "entries": [
                    {
                        "time": "14:05",
                        "end": None,
                        "text": "Started → [[acme]]",
                        "links": ["acme"],
                    }
                ],
            }
        ],
        "count": 1,
        "truncated": False,
    }

    lint = await client.get("/v1/lint")
    assert lint.status_code == 200
    assert lint.json()["notes_checked"] == 3

    handoff = await client.put("/v1/handoff", json={"content": "## Goal\n\nContinue [[acme]].\n"})
    assert handoff.status_code == 200
    assert handoff.json()["path"] == "handoff.md"

    context = await client.get("/v1/context", params={"task": "acme"})
    assert context.status_code == 200
    body = context.json()
    assert body["base"]["timezone"] == "America/Cuiaba"
    assert body["handoff"].startswith("<!-- handoff written by guilherme")
    assert body["stats"]["notes"] == 3
    assert body["active_workstreams"] == []
    assert body["task"] is None, "no workstream mentions the task"
    assert body["guide"] is None


async def test_errors_carry_their_status_and_code(client):
    assert (await client.get("/v1/notes/nowhere")).status_code == 404
    assert (await client.get("/v1/notes/nowhere")).json()["error"]["code"] == "not_found"

    await client.put("/v1/notes/acme", json=ACME)
    refused = await client.put("/v1/notes/acme", headers=AS_COLLABORATOR, json=ACME)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"
    assert "created by 'guilherme'" in refused.json()["error"]["message"]

    rejected = await client.post("/v1/entries", json={"target": "acme", "text": "See [[nowhere]]."})
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "invalid_content"
    assert [issue["code"] for issue in rejected.json()["error"]["details"]] == ["broken-link"]

    bad_date = await client.get("/v1/timeline", params={"from": "yesterday"})
    assert bad_date.status_code == 400
    assert bad_date.json()["error"]["code"] == "bad_request"

    unknown_type = await client.get("/v1/notes/search", params={"q": "a", "type": "widget"})
    assert unknown_type.status_code == 400

    malformed = await client.post("/v1/entries", json={"text": "No target."})
    assert malformed.status_code == 422
    assert malformed.json()["detail"][0]["loc"] == ["body", "target"]


async def test_the_api_documentation_lists_every_operation(client):
    response = await client.get("/openapi.json")

    assert response.status_code == 200
    assert sorted(response.json()["paths"]) == [
        "/",
        "/graph",
        "/health",
        "/v1/agents",
        "/v1/agents/{agent_id}",
        "/v1/backup",
        "/v1/backup/sync",
        "/v1/context",
        "/v1/documents",
        "/v1/documents/search",
        "/v1/documents/{document_id}",
        "/v1/entries",
        "/v1/graph",
        "/v1/graph/metrics",
        "/v1/handoff",
        "/v1/inbox",
        "/v1/inbox/read",
        "/v1/lint",
        "/v1/notes/search",
        "/v1/notes/{note_id}",
        "/v1/notes/{note_id}/links",
        "/v1/procedures/{procedure_id}",
        "/v1/procedures/{procedure_id}/replay",
        "/v1/tasks",
        "/v1/tasks/{task_id}",
        "/v1/tasks/{task_id}/handoff",
        "/v1/timeline",
    ]
    assert (await client.get("/docs")).status_code == 200


async def test_an_agent_can_be_created_listed_and_revoked_over_rest(client):
    refused = await client.post(
        "/v1/agents", headers=AS_COLLABORATOR, json={"id": "helper", "role": "collaborator"}
    )
    assert refused.status_code == 403

    created = await client.post("/v1/agents", json={"id": "helper", "role": "collaborator"})
    assert created.status_code == 201
    token = created.json()["token"]
    assert created.json()["agent"] == {
        "id": "helper",
        "role": "collaborator",
        "source": "service",
        "created_by": "guilherme",
        "created_at": "2026-12-03T14:05:00-04:00",
        "revoked_at": None,
    }

    # The new token is accepted at once, with the role it was given.
    helper = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/v1/context", headers=helper)).status_code == 200
    assert (
        await client.post(
            "/v1/agents", headers=helper, json={"id": "friend", "role": "collaborator"}
        )
    ).status_code == 403

    listed = (await client.get("/v1/agents")).json()["agents"]
    assert [(item["id"], item["source"]) for item in listed] == [
        ("guilherme", "configuration"),
        ("support-bot", "configuration"),
        ("helper", "service"),
    ]
    assert token not in str(listed)

    duplicate = await client.post("/v1/agents", json={"id": "helper", "role": "collaborator"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"
    unknown_role = await client.post("/v1/agents", json={"id": "friend", "role": "admin"})
    assert unknown_role.status_code == 400

    revoked = await client.delete("/v1/agents/helper")
    assert revoked.status_code == 200
    assert revoked.json()["agent"]["revoked_at"] == "2026-12-03T14:05:00-04:00"
    assert (await client.get("/v1/context", headers=helper)).status_code == 401

    declared = await client.delete("/v1/agents/support-bot")
    assert declared.status_code == 409
    assert (await client.delete("/v1/agents/nobody")).status_code == 404


async def test_the_mcp_endpoint_answers_only_with_a_token(client):
    refused = await client.post("/mcp", json=MCP_INITIALIZE, headers={**MCP_HEADERS, **NO_TOKEN})

    assert refused.status_code == 401

    response = await asyncio.wait_for(
        client.post("/mcp", json=MCP_INITIALIZE, headers=MCP_HEADERS), 30
    )

    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert "Hippocampus Memory" in response.text


async def test_search_and_tasks_take_a_persona_over_rest(client):
    pricing = {
        "type": "decision",
        "body": "# Pricing\n\nFixed.",
        "fields": {"persona": "marketing"},
    }
    written = await client.put("/v1/notes/pricing", json=pricing)
    assert written.json()["note"]["frontmatter"]["persona"] == "marketing"
    await client.put(
        "/v1/notes/budget", json={"type": "decision", "body": "# Pricing of the budget\n\nYearly."}
    )

    searched = await client.get("/v1/notes/search", params={"q": "pricing", "persona": "marketing"})
    assert ([hit["id"] for hit in searched.json()["hits"]], searched.json()["persona"]) == (
        ["pricing"],
        "marketing",
    )
    refused = await client.get("/v1/notes/search", params={"q": "pricing", "persona": "two\nlines"})
    assert (refused.status_code, refused.json()["error"]["code"]) == (400, "bad_request")

    created = await client.post(
        "/v1/tasks", json={"id": "ads", "title": "Post the ads", "persona": "marketing"}
    )
    assert (created.status_code, created.json()["task"]["persona"]) == (201, "marketing")
    await client.post("/v1/tasks", json={"id": "books", "title": "Close the books"})
    listed = await client.get("/v1/tasks", params={"persona": "marketing"})
    assert [task["id"] for task in listed.json()["tasks"]] == ["ads"]

    changed = await client.patch("/v1/tasks/books", json={"persona": "finance"})
    assert changed.json()["entry"] == "- 2026-12-03 14:05 persona: none → finance (guilherme)"
    removed = await client.patch("/v1/tasks/books", json={"persona": ""})
    assert removed.json()["task"]["persona"] is None
