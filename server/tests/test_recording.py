"""Tests for recorded procedures: the readable steps, the replay script and the secrets."""

import pytest

from hippocampus_memory.domain.errors import (
    BadRequestError,
    ConflictError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.identity import Agent
from hippocampus_memory.rules import recording
from hippocampus_memory.service import BrainService

pytestmark = pytest.mark.anyio

LOGIN = [
    {"action": "open", "target": "https://panel.example.com/login"},
    {"action": "type", "target": "the Email field", "variable": "email"},
    {"action": "type", "target": "the Password field", "variable": "password"},
    {"action": "click", "target": "the Sign in button", "expect": "the dashboard opens"},
    {"action": "assert", "target": "the text Dashboard"},
]


def test_a_flow_becomes_a_procedure_with_readable_steps(service: BrainService, collaborator: Agent):
    result = service.record_procedure(
        collaborator, "panel-login", "Sign in to the panel", LOGIN, purpose="Daily check."
    )

    note = service.read_note("panel-login")
    assert result["note"]["path"] == "knowledge/procedures/panel-login.md"
    assert result["variables"] == ["email", "password"]
    assert result["replayable"] is False
    assert result["commit"]
    assert note["frontmatter"]["type"] == "procedure"
    assert "1. Open `https://panel.example.com/login`." in note["body"]
    assert "3. Type {{password}} into the Password field." in note["body"]
    assert "Expect: the dashboard opens." in note["body"]
    assert "```replay" not in note["body"]
    assert service.lint()["issues"] == []


def test_a_stable_flow_also_keeps_a_replay_script(service: BrainService, collaborator: Agent):
    service.record_procedure(collaborator, "panel-login", "Sign in", LOGIN, stable=True)

    replay = service.get_replay("panel-login")

    assert replay["variables"] == ["email", "password"]
    assert replay["steps"][0] == {"action": "open", "target": "https://panel.example.com/login"}
    assert replay["steps"][2] == {
        "action": "type",
        "target": "the Password field",
        "variable": "password",
    }
    assert len(replay["steps"]) == len(LOGIN)
    assert service.read_note("panel-login")["frontmatter"]["replay"] == "stable"
    assert service.lint()["issues"] == []


def test_a_procedure_not_marked_stable_has_no_replay(service: BrainService, collaborator: Agent):
    service.record_procedure(collaborator, "panel-login", "Sign in", LOGIN)

    with pytest.raises(NotFoundError, match="no replay script"):
        service.get_replay("panel-login")


def test_a_replay_of_something_that_is_not_a_procedure_is_refused(
    service: BrainService, owner: Agent
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")

    with pytest.raises(BadRequestError, match="not a procedure"):
        service.get_replay("acme")


def test_a_private_field_needs_a_variable_whatever_the_value(
    service: BrainService, collaborator: Agent
):
    steps = [{"action": "type", "target": "the Password field", "value": "hunter2"}]

    with pytest.raises(InvalidContentError) as error:
        service.record_procedure(collaborator, "panel-login", "Sign in", steps)

    assert "looks private" in error.value.details[0]["message"]
    assert "hunter2" not in str(error.value.details)
    assert service.find_notes("hunter2")["hits"] == []


def test_a_credential_in_a_value_is_refused(service: BrainService, collaborator: Agent):
    steps = [
        {"action": "type", "target": "the Notes field", "value": "sk-" + "a1b2c3d4e5f6g7h8i9j0k1"}
    ]

    with pytest.raises(InvalidContentError) as error:
        service.record_procedure(collaborator, "notes-flow", "Notes", steps)

    assert any(item["code"] == "secret" for item in error.value.details)


def test_an_address_with_a_password_or_a_token_is_not_recorded(
    service: BrainService, collaborator: Agent
):
    with_user = [{"action": "open", "target": "https://admin:s3cret@panel.example.com/"}]
    with_token = [{"action": "open", "target": "https://panel.example.com/?token=abc123def456"}]

    for steps in (with_user, with_token):
        with pytest.raises(InvalidContentError):
            service.record_procedure(collaborator, "panel-open", "Open", steps)
    assert service.find_notes("panel")["hits"] == []


def test_every_problem_of_the_steps_is_reported_at_once(service: BrainService, collaborator: Agent):
    steps = [
        {"action": "dance", "target": "x"},
        {"action": "click"},
        {"action": "type", "target": "the Name field"},
        {"action": "open", "target": "not a url"},
        {"action": "click", "target": "ok", "colour": "red"},
    ]

    with pytest.raises(InvalidContentError) as error:
        service.record_procedure(collaborator, "bad-flow", "Bad", steps)

    assert [item["message"].split(":")[0] for item in error.value.details] == [
        "step 1",
        "step 2",
        "step 3",
        "step 4",
        "step 5",
    ]


def test_a_recording_needs_steps_and_not_too_many(service: BrainService, collaborator: Agent):
    with pytest.raises(InvalidContentError):
        service.record_procedure(collaborator, "empty-flow", "Empty", [])
    too_long = [{"action": "click", "target": f"button {n}"} for n in range(31)]
    with pytest.raises(InvalidContentError, match="breaks a rule"):
        service.record_procedure(collaborator, "long-flow", "Long", too_long)


def test_the_id_and_the_title_are_checked(service: BrainService, collaborator: Agent):
    with pytest.raises(BadRequestError, match="invalid procedure id"):
        service.record_procedure(collaborator, "Bad Id", "Title", LOGIN)
    with pytest.raises(BadRequestError, match="needs a title"):
        service.record_procedure(collaborator, "fine-id", "  ", LOGIN)


def test_recording_again_replaces_it_for_its_author_and_the_owner_only(
    service: BrainService, collaborator: Agent, owner: Agent
):
    service.record_procedure(collaborator, "panel-login", "Sign in", LOGIN)
    shorter = LOGIN[:2]

    service.record_procedure(collaborator, "panel-login", "Sign in", shorter, stable=True)
    assert len(service.get_replay("panel-login")["steps"]) == 2

    service.record_procedure(owner, "panel-login", "Sign in", LOGIN)
    assert service.read_note("panel-login")["frontmatter"]["author"] == "support-bot"
    other = Agent("other-bot", collaborator.role)
    with pytest.raises(PermissionDeniedError):
        service.record_procedure(other, "panel-login", "Sign in", LOGIN)


def test_an_id_of_another_type_is_not_overwritten(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")

    with pytest.raises(ConflictError, match="not to a procedure"):
        service.record_procedure(owner, "acme", "Acme", LOGIN)


def test_a_replay_script_edited_into_something_invalid_is_reported(
    service: BrainService, owner: Agent
):
    service.record_procedure(owner, "panel-login", "Sign in", LOGIN, stable=True)
    note = service.read_note("panel-login")
    broken = note["body"].replace('"action":"click"', '"action":"clck"')
    service.write_note(owner, "panel-login", "procedure", broken, fields={"replay": "stable"})

    with pytest.raises(BadRequestError, match="damaged"):
        service.get_replay("panel-login")


def test_the_script_round_trips_through_the_parser():
    steps, issues = recording.parse_steps(LOGIN)
    body = recording.render_body("T", "", steps, stable=True, recorded_by="a")

    assert issues == []
    assert recording.extract_script(body) == [step.to_dict() for step in steps]
    assert recording.extract_script("# T\n\nNo script.\n") is None


async def test_the_rest_routes_record_and_replay(client):
    payload = {
        "title": "Sign in to the panel",
        "steps": LOGIN,
        "stable": True,
    }

    recorded = await client.put("/v1/procedures/panel-login", json=payload)
    replay = await client.get("/v1/procedures/panel-login/replay")
    refused = await client.put(
        "/v1/procedures/panel-secret",
        json={
            "title": "Leak",
            "steps": [{"action": "type", "target": "the Senha field", "value": "abc123"}],
        },
    )

    assert recorded.status_code == 200
    assert recorded.json()["variables"] == ["email", "password"]
    assert replay.status_code == 200
    assert replay.json()["steps"][1]["variable"] == "email"
    assert refused.status_code == 422
    assert (await client.get("/v1/procedures/nothing/replay")).status_code == 404
