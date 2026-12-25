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
    # Without an embedding service, a search by meaning falls back to the words.
    by_meaning = await client.get(
        "/v1/notes/search", params={"q": "client", "type": "org", "meaning": "true"}
    )
    assert (by_meaning.json()["mode"], [hit["id"] for hit in by_meaning.json()["hits"]]) == (
        "words",
        ["acme"],
    )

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
                        "text": "Started → [[acme]] (guilherme)",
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
        "/v1/changes",
        "/v1/context",
        "/v1/documents",
        "/v1/documents/search",
        "/v1/documents/{document_id}",
        "/v1/entries",
        "/v1/graph",
        "/v1/graph/metrics",
        "/v1/handoff",
        "/v1/inbox",
        "/v1/inbox/all",
        "/v1/inbox/read",
        "/v1/lint",
        "/v1/notes/search",
        "/v1/notes/{note_id}",
        "/v1/notes/{note_id}/links",
        "/v1/presence",
        "/v1/procedures/{procedure_id}",
        "/v1/procedures/{procedure_id}/replay",
        "/v1/projects/{project_id}/context",
        "/v1/review",
        "/v1/review/{key}",
        "/v1/tasks",
        "/v1/tasks/{task_id}",
        "/v1/tasks/{task_id}/handoff",
        "/v1/timeline",
        "/v1/workstreams/{workstream_id}/state",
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


async def test_the_project_of_a_task_is_set_and_cleared_over_rest(client):
    """The project of a task that already exists is settled through this route.

    It is the only way to address work whose workstream spans no single
    project, so it has to survive the REST layer, where the field is new.
    """
    await client.post("/v1/tasks", json={"id": "paint", "title": "Paint it"})

    changed = await client.patch("/v1/tasks/paint", json={"scope": "/srv/acme/"})
    assert changed.json()["task"]["scope"] == "/srv/acme"
    assert "scope: none → /srv/acme" in changed.json()["entry"]

    here = await client.get("/v1/tasks", headers={"X-Hippocampus-Scope": "/srv/beta"})
    assert [task["id"] for task in here.json()["tasks"]] == []
    assert [task["id"] for task in here.json()["other_scopes"]] == ["paint"]

    removed = await client.patch("/v1/tasks/paint", json={"scope": ""})
    assert removed.json()["task"]["scope"] is None
    back = await client.get("/v1/tasks", headers={"X-Hippocampus-Scope": "/srv/beta"})
    assert [task["id"] for task in back.json()["tasks"]] == ["paint"]


async def test_a_task_is_set_aside_and_brought_back_over_rest(client):
    created = await client.post(
        "/v1/tasks", json={"id": "paint", "title": "Paint it", "defer_until": "2026-12-08"}
    )
    assert created.json()["task"]["defer_until"] == "2026-12-08"
    assert created.json()["task"]["opened_at"] == "2026-12-03 14:05"

    listed = await client.get("/v1/tasks")
    assert [task["defer_until"] for task in listed.json()["tasks"]] == ["2026-12-08"]

    removed = await client.patch("/v1/tasks/paint", json={"defer_until": ""})
    assert removed.json()["task"]["defer_until"] is None

    gone = await client.patch("/v1/tasks/paint", json={"defer_until": "2020-01-01"})
    assert gone.status_code == 400


PERSONA_HEADER = {"X-Hippocampus-Persona": "script"}


async def test_a_connection_can_declare_the_persona_its_writes_are_made_under(client):
    """One token often serves several sessions at once, one per role.

    Without the header each of them has to repeat the persona in every call,
    and the one that forgets writes a note nobody can tell apart.
    """
    written = await client.put(
        "/v1/notes/opening",
        json={"type": "fact", "body": "# Opening\n\nThe show opens on a wide shot."},
        headers=PERSONA_HEADER,
    )
    created = await client.post(
        "/v1/tasks", json={"id": "scene-one", "title": "Write scene one"}, headers=PERSONA_HEADER
    )

    assert written.json()["note"]["frontmatter"]["persona"] == "script"
    assert (created.status_code, created.json()["task"]["persona"]) == (201, "script")


async def test_what_the_call_says_wins_over_what_the_connection_declares(client):
    """The header is a default for what was left out, never an override."""
    written = await client.put(
        "/v1/notes/budget",
        json={
            "type": "fact",
            "body": "# Budget\n\nThe budget is set.",
            "fields": {"persona": "finance"},
        },
        headers=PERSONA_HEADER,
    )
    created = await client.post(
        "/v1/tasks",
        json={"id": "invoices", "title": "Send the invoices", "persona": "finance"},
        headers=PERSONA_HEADER,
    )

    assert written.json()["note"]["frontmatter"]["persona"] == "finance"
    assert created.json()["task"]["persona"] == "finance"


async def test_changing_a_task_never_takes_the_persona_from_the_connection(client):
    """A pane that only adds a note would otherwise relabel someone else's task.

    The header is a default for what is created, not a stamp on what is
    touched: to change the persona of a task, say so.
    """
    await client.post("/v1/tasks", json={"id": "mixing", "title": "Mix the audio"})

    noted = await client.patch(
        "/v1/tasks/mixing", json={"note": "Started."}, headers=PERSONA_HEADER
    )
    named = await client.patch(
        "/v1/tasks/mixing", json={"persona": "audio"}, headers=PERSONA_HEADER
    )

    assert noted.json()["task"]["persona"] is None
    assert named.json()["task"]["persona"] == "audio"


async def test_a_connection_that_declares_no_persona_writes_none(client):
    """The header is optional, and nothing changes for a client that omits it."""
    written = await client.put(
        "/v1/notes/plain", json={"type": "fact", "body": "# Plain\n\nNothing declared."}
    )
    created = await client.post("/v1/tasks", json={"id": "plain-task", "title": "Do the thing"})

    assert written.json()["note"]["frontmatter"].get("persona") is None
    assert created.json()["task"]["persona"] is None


async def test_an_empty_persona_in_the_call_turns_the_header_off(client):
    """A session with a persona still needs a way to write without one."""
    written = await client.put(
        "/v1/notes/shared",
        json={"type": "fact", "body": "# Shared\n\nFor everyone.", "fields": {"persona": ""}},
        headers=PERSONA_HEADER,
    )
    created = await client.post(
        "/v1/tasks",
        json={"id": "shared-task", "title": "Everyone's task", "persona": ""},
        headers=PERSONA_HEADER,
    )

    assert written.json()["note"]["frontmatter"].get("persona") in (None, "")
    assert created.json()["task"]["persona"] is None


async def test_the_project_a_session_declares_decides_what_it_is_shown(client):
    """The header is read by the same middleware that authenticates, for REST and MCP alike.

    Two sessions share this token. Each one asks for its tasks and gets its
    own, with the other's set apart instead of mixed in.
    """
    for note_id, repo in (("acme-rollout", "/srv/acme"), ("beta-rollout", "/srv/beta")):
        await client.put(
            f"/v1/notes/{note_id}",
            json={
                "type": "workstream",
                "body": f"# {note_id}\n\nWork.\n\n**State (2026-12-03):** running.",
                "fields": {"status": "active", "repos": [repo]},
            },
        )
    await client.post(
        "/v1/tasks", json={"id": "ship-acme", "title": "A", "workstream": "acme-rollout"}
    )
    await client.post(
        "/v1/tasks", json={"id": "ship-beta", "title": "B", "workstream": "beta-rollout"}
    )

    here = await client.get("/v1/tasks", headers={"X-Hippocampus-Scope": "/srv/acme/server"})
    blind = await client.get("/v1/tasks")

    assert [task["id"] for task in here.json()["tasks"]] == ["ship-acme"]
    assert [task["id"] for task in here.json()["other_scopes"]] == ["ship-beta"]
    # A session that declares nothing keeps seeing everything, as before.
    assert sorted(task["id"] for task in blind.json()["tasks"]) == ["ship-acme", "ship-beta"]
    assert (blind.json()["scope"], blind.json()["other_scopes"]) == (None, None)


async def test_a_task_a_session_creates_belongs_to_the_project_it_is_working_on(client):
    """Nobody has to remember: this is how most tasks get a project at all."""
    created = await client.post(
        "/v1/tasks",
        json={"id": "fix-it", "title": "Fix it"},
        headers={"X-Hippocampus-Scope": "/srv/acme"},
    )

    assert created.json()["task"]["scope"] == "/srv/acme"


async def test_the_feed_of_changes_walks_with_its_cursor(client):
    """The shape a poller depends on: a cursor in, changes out, the cursor back."""
    start = (await client.get("/v1/changes")).json()
    await client.post("/v1/tasks", json={"id": "ship-it", "title": "Ship it"})

    page = (await client.get("/v1/changes", params={"since": start["next_cursor"]})).json()
    again = (await client.get("/v1/changes", params={"since": page["next_cursor"]})).json()

    assert start["changes"] == [] and start["gap"] is False
    assert [change["id"] for change in page["changes"]] == ["ship-it"]
    assert page["changes"][0]["kind"] == "task"
    assert again["changes"] == []


async def test_the_feed_is_not_narrowed_by_the_session_of_whoever_polls_it(client):
    """What polls this routes for every session, so its own project must not filter it."""
    start = (await client.get("/v1/changes")).json()["next_cursor"]
    await client.post(
        "/v1/tasks",
        json={"id": "far-away", "title": "Far away"},
        headers={"X-Hippocampus-Scope": "/srv/acme"},
    )

    seen = await client.get(
        "/v1/changes",
        params={"since": start},
        headers={"X-Hippocampus-Scope": "/srv/somewhere-else"},
    )

    assert [change["id"] for change in seen.json()["changes"]] == ["far-away"]


async def test_a_cursor_that_is_not_one_is_refused(client):
    refused = await client.get("/v1/changes", params={"since": "yesterday"})

    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "bad_request"
    assert "cursor" in refused.json()["error"]["message"]
