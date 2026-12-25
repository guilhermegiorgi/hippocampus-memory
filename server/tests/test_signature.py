"""Tests for the signature of a write: the agent, and which of its sessions wrote."""

import asyncio
import dataclasses
import datetime as dt
import json
import re
import subprocess

import pytest

from conftest import COLLABORATOR_TOKEN, NOW
from hippocampus_memory.domain.identity import Agent, Role
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.rules.signature import commit_trailers, project_name, sign
from hippocampus_memory.service import BrainService
from hippocampus_memory.storage.inbox import InboxStore
from test_api import MCP_HEADERS, MCP_INITIALIZE

ACME = "/home/ana/work/acme"
AS_COLLABORATOR = {"Authorization": f"Bearer {COLLABORATOR_TOKEN}"}


def session_of(agent: Agent, scope: str | None = ACME, **declared) -> Agent:
    return dataclasses.replace(agent, scope=scope, **declared)


def open_renewal(service: BrainService, owner: Agent) -> None:
    body = "# Renewal\n\nOf the contract."
    service.write_note(owner, "renewal", "workstream", body, fields={"status": "active"})


@pytest.mark.parametrize(
    ("scope", "persona", "expected"),
    [
        (None, None, "atlas; phone"),
        (ACME, None, "atlas; @acme; phone"),
        (ACME + "/", "editor", "atlas; @acme · editor; phone"),
        (None, "editor", "atlas; @- · editor; phone"),
        (r"C:\work\Acme", None, "atlas; @Acme; phone"),
        # The folder of a person is not a project, and its name is a person's.
        ("/home/ana", None, "atlas; phone"),
        (r"C:\Users\ana", None, "atlas; phone"),
        ("/", None, "atlas; phone"),
        # What a header says never closes the signature, and never makes a link.
        ("/srv/a) (guilherme", "x; y) [[acme]]", "atlas; @a guilherme · x y acme; phone"),
        ("/srv/a\nb", None, "atlas; @a b; phone"),
        ("/srv/hc_" + "a1B2c3D4" * 5, None, "atlas; phone"),
        ("/srv/" + "a" * 500, None, "atlas; phone"),
        ("/srv/Coração do Café", None, "atlas; @Coração do Café; phone"),
        ("/srv/Cafe\u0301", None, "atlas; @Café; phone"),
    ],
)
def test_the_signature_says_the_agent_then_what_its_session_declared(scope, persona, expected):
    agent = Agent("atlas", Role.CURATOR, scope=scope, persona=persona)

    assert sign(agent, "phone") == expected


def test_a_long_name_is_cut_and_the_whole_path_stays_in_the_commit():
    agent = Agent("atlas", Role.CURATOR, scope="/srv/" + "acme-" * 30)

    assert len(project_name(agent.scope) or "") <= 60
    assert commit_trailers(agent) == f"Scope: {agent.scope}"


def test_what_a_session_declares_does_not_make_it_another_agent(collaborator: Agent):
    assert session_of(collaborator, persona="editor", session="tab-1") == collaborator
    assert session_of(collaborator).to_dict() == collaborator.to_dict()


def test_every_dated_write_is_signed_with_the_project(
    service: BrainService, owner: Agent, collaborator: Agent
):
    here = session_of(collaborator, persona="editor")
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    open_renewal(service, owner)
    service.create_task(here, "sign", "Sign it", workstream="renewal")

    entries = [
        service.append_entry(here, "acme", "Called.", source="phone")["entry"],
        service.append_entry(here, "timeline", "Called.")["entry"],
        service.update_task(here, "sign", status="doing")["entry"],
    ]
    service.handoff_task(here, "sign", "guilherme", done="Drafted.", next="Review.")
    handoff = next(x for x in service.read_note("sign")["body"].splitlines() if "handoff:" in x)
    state = service.update_state(here, "renewal", "Waiting for the price.", source="phone")

    assert entries[0] == "- 2026-12-03 14:05 Called. (support-bot; @acme · editor; phone)"
    assert entries[1] == "- 14:05 Called. (support-bot; @acme · editor)"
    assert entries[2].endswith("(support-bot; @acme · editor)")
    assert handoff.endswith("handoff: support-bot → guilherme (support-bot; @acme · editor)")
    assert state["state"]["text"].endswith("(support-bot; @acme · editor; phone)")


def test_the_id_alone_still_owns_what_the_agent_wrote(
    service: BrainService, collaborator: Agent, base_root
):
    """The author of a note and of a commit is the agent, whichever session wrote."""
    here = session_of(collaborator, persona="editor", session="tab-1")
    written = service.write_note(here, "cache", "fact", "# Cache\n\nIt is warm.")
    elsewhere = session_of(collaborator, "/srv/other")
    replaced = service.write_note(
        elsewhere,
        "cache",
        "fact",
        "# Cache\n\nIt is cold.",
        expected_version=written["note"]["version"],
    )
    log = subprocess.run(
        ["git", "-C", str(base_root), "log", "-2", "--reverse", "--format=%an|%ae|%s|%b%x00"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\x00")

    assert replaced["note"]["author"] == "support-bot"
    name, email, subject, body = log[0].strip().split("|")
    assert (name, email.split("@")[0], subject) == ("support-bot",) * 2 + ("write_note: cache",)
    assert body.strip() == f"Scope: {ACME}\nPersona: editor\nSession: tab-1"
    assert log[1].strip().endswith("|Scope: /srv/other")


def test_a_state_of_the_same_agent_and_day_is_still_updated_in_place(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """A State signed before projects were, or in another project, is the same agent's."""
    open_renewal(service, owner)
    service.update_state(collaborator, "renewal", "Drafted.")
    second = service.update_state(session_of(collaborator), "renewal", "Sent.")
    third = service.update_state(session_of(collaborator, "/srv/other"), "renewal", "Signed.")
    body = service.read_note("renewal")["body"]

    assert "Drafted. (support-bot)" in second["replaced"]
    assert "Sent. (support-bot; @acme)" in third["replaced"]
    assert body.count("**State (") == 1


def test_the_housekeeping_of_the_curator_still_does_not_move_the_work(
    service: BrainService, owner: Agent, curator: Agent
):
    open_renewal(service, owner)
    service.update_state(owner, "renewal", "Waiting.")
    service.clock = FixedClock(NOW + dt.timedelta(days=4))

    service.append_entry(session_of(curator), "renewal", "Renamed.")
    assert "state-behind" not in str(service.lint())

    service.append_entry(session_of(owner), "renewal", "The price came.")
    assert "state-behind" in str(service.lint())


#: How the readers of a base outside this repository find who wrote an entry.
READER = re.compile(r"^([\s\S]*?)\s*\(([a-z0-9-]+)(?:;\s*([\s\S]*?))?\)\s*$")


def test_a_reader_of_the_old_form_still_finds_the_agent(collaborator: Agent):
    signed = f"Called. ({sign(session_of(collaborator, persona='editor'), 'phone')})"

    assert READER.match(signed).groups() == ("Called.", "support-bot", "@acme · editor; phone")


def test_a_message_says_which_session_sent_it(
    service: BrainService, owner: Agent, collaborator: Agent
):
    here = session_of(collaborator, persona="editor", session="tab-1")

    service.send_message(here, "guilherme", "May I?", scope="/srv/reader")
    message = service.list_inbox(owner)["messages"][0]

    assert (message["from"], message["scope"], message["session"]) == (
        "support-bot",
        "/srv/reader",
        None,
    ), "what the sender declares never routes the message"
    assert (message["from_scope"], message["from_persona"], message["from_session"]) == (
        ACME,
        "editor",
        "tab-1",
    )


def test_an_inbox_written_before_senders_declared_anything_is_read(tmp_path):
    old = {"id": "msg-1", "sender": "a1", "recipient": "b1", "body": "Hi", "created_at": "x"}
    path = tmp_path / "inbox.json"
    path.write_text(json.dumps({"version": 1, "messages": [old]}))

    message = InboxStore(path).for_recipient("b1")[0].to_dict()

    assert (message["from_scope"], message["from_persona"], message["from_session"]) == (None,) * 3


@pytest.mark.anyio
@pytest.mark.parametrize("encoding", ["utf-8", "latin-1"])
async def test_the_headers_sign_a_write_over_rest_and_over_mcp(client, encoding):
    """Both adapters read the same headers, whichever way the client sends an accent."""
    declared = {
        **AS_COLLABORATOR,
        "X-Hippocampus-Scope": "/srv/Café".encode(encoding),
        "X-Hippocampus-Persona": "editor",
    }
    rest = await client.post(
        "/v1/entries", json={"target": "timeline", "text": "By REST."}, headers=declared
    )
    call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "append_entry",
            "arguments": {"target": "timeline", "text": "By MCP.", "source": "phone"},
        },
    }
    opened = await asyncio.wait_for(
        client.post("/mcp", json=MCP_INITIALIZE, headers={**MCP_HEADERS, **declared}), 30
    )
    session = {"Mcp-Session-Id": opened.headers.get("mcp-session-id", "")}
    mcp = await asyncio.wait_for(
        client.post("/mcp", json=call, headers={**MCP_HEADERS, **declared, **session}), 30
    )

    assert rest.json()["entry"].endswith("By REST. (support-bot; @Café · editor)")
    data = next(line for line in mcp.text.splitlines() if line.startswith("data: "))
    text = json.loads(data[6:])["result"]["content"][0]["text"]
    assert json.loads(text)["entry"].endswith("By MCP. (support-bot; @Café · editor; phone)")
