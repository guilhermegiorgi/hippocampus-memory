"""Tests for tasks: the notes a task board reads and the handovers between agents."""

from pathlib import Path

import httpx
import pytest

from hippocampus_memory.domain.errors import (
    BadRequestError,
    ConflictError,
    InvalidContentError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.identity import Agent
from hippocampus_memory.service import BrainService

pytestmark = pytest.mark.anyio

ACME = "# Acme\n\nA client."
WORKSTREAM = "# Renewal with Acme\n\nRenew the contract.\n\n**State (2026-12-03):**\n\n- Started.\n"
STAMP = "2026-12-03 14:05"


def test_a_task_is_created_open_with_the_fields_a_board_reads(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", ACME)
    service.write_note(owner, "renewal", "workstream", WORKSTREAM, fields={"status": "active"})

    created = service.create_task(
        owner,
        "send-proposal",
        "Send the proposal",
        "For [[acme]].",
        done_when="Acme answers.",
        workstream="renewal",
        due="2026-12-10",
    )

    assert created["task"] == {
        "id": "send-proposal",
        "type": "task",
        "title": "Send the proposal",
        "path": "workstreams/tasks/send-proposal.md",
        "author": "guilherme",
        "status": "open",
        "assignee": None,
        "persona": None,
        "workstream": "renewal",
        "scope": None,
        "due": "2026-12-10",
        "defer_until": None,
        "opened": "2026-12-03",
        "opened_at": STAMP,
        "closed": None,
        "triaged": None,
        "updated": STAMP,
    }
    assert created["commit"]
    note = service.read_note("send-proposal")
    assert (
        note["body"].strip()
        == "# Send the proposal\n\nFor [[acme]].\n\n**Done when:** Acme answers."
    )
    assert note["frontmatter"]["workstream"] == "renewal"


def test_an_agent_takes_an_unassigned_task_and_finishes_it_with_a_note(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.create_task(owner, "send-proposal", "Send the proposal")

    taken = service.update_task(collaborator, "send-proposal", status="doing")

    assert (taken["task"]["status"], taken["task"]["assignee"]) == ("doing", "support-bot")
    assert taken["entry"] == (
        f"- {STAMP} status: open → doing; assignee: nobody → support-bot (support-bot)"
    )
    with pytest.raises(BadRequestError, match="not marked 'done' without a note"):
        service.update_task(collaborator, "send-proposal", status="done")

    done = service.update_task(collaborator, "send-proposal", status="done", note="Sent.")

    assert done["task"]["closed"] == "2026-12-03"
    assert service.read_note("send-proposal")["body"].endswith(
        f"- {STAMP} status: doing → done — Sent. (support-bot)\n"
    )
    assert service.list_tasks()["tasks"] == [], "a finished task leaves the default listing"
    reopened = service.update_task(owner, "send-proposal", status="open", note="Acme asked again.")
    assert (reopened["task"]["status"], reopened["task"]["closed"]) == ("open", None)


def test_only_the_agent_holding_a_task_changes_it(
    service: BrainService, owner: Agent, curator: Agent, collaborator: Agent
):
    service.create_task(owner, "held", "A held task", assignee="guilherme")
    service.create_task(owner, "free", "A free task")

    with pytest.raises(PermissionDeniedError, match="may change only a task assigned to it"):
        service.update_task(collaborator, "held", status="doing")
    with pytest.raises(PermissionDeniedError, match="may hand over only a task assigned"):
        service.handoff_task(collaborator, "held", "support-bot", "a", "b")
    # A task nobody holds is closed only by the owner or the curator.
    with pytest.raises(PermissionDeniedError, match="may mark as finished only a task assigned"):
        service.update_task(collaborator, "free", status="done", note="Did it.")

    assert service.update_task(curator, "held", status="doing")["task"]["status"] == "doing"
    dropped = service.update_task(owner, "free", status="dropped", note="No longer needed.")
    assert (dropped["task"]["status"], dropped["task"]["closed"]) == ("dropped", "2026-12-03")


def test_a_blocked_task_says_what_blocks_it(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.create_task(owner, "sign", "Sign the contract", assignee="support-bot")

    with pytest.raises(BadRequestError, match="without a note"):
        service.update_task(collaborator, "sign", status="blocked")
    blocked = service.update_task(
        collaborator,
        "sign",
        status="blocked",
        assignee="guilherme",
        note="Waiting for the owner to approve the price.",
    )

    assert (blocked["task"]["status"], blocked["task"]["assignee"]) == ("blocked", "guilherme")
    assert [task["id"] for task in service.list_tasks(assignee="guilherme")["tasks"]] == ["sign"]


def test_a_handover_moves_the_task_and_leaves_the_next_agent_what_it_needs(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.create_task(owner, "sign", "Sign the contract", assignee="guilherme")

    result = service.handoff_task(
        owner,
        "sign",
        "support-bot",
        "The draft is written.",
        "Review the draft.",
        blocked="Waiting for the price list.",
    )

    assert (result["task"]["status"], result["task"]["assignee"]) == ("open", "support-bot")
    assert result["handoff"] == {
        "from": "guilherme",
        "to": "support-bot",
        "at": STAMP,
        "done": "The draft is written.",
        "next": "Review the draft.",
        "blocked": "Waiting for the price list.",
    }
    assert service.read_note("sign")["body"].endswith(
        f"- {STAMP} handoff: guilherme → support-bot (guilherme)\n"
        "  - Done: The draft is written.\n"
        "  - Next: Review the draft.\n"
        "  - Blocked: Waiting for the price list.\n"
    )
    # The agent that received the task finds it in its context.
    context = service.get_context("sign", agent=collaborator)
    assert [task["id"] for task in context["open_tasks"]] == ["sign"]
    assert context["task"]["task"]["title"] == "Sign the contract"
    assert context["agent"] == {"id": "support-bot", "role": "collaborator"}


def test_a_handover_needs_another_known_agent_and_says_what_was_done(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.create_task(owner, "sign", "Sign the contract", assignee="support-bot")

    with pytest.raises(BadRequestError, match="what was done and what comes next"):
        service.handoff_task(collaborator, "sign", "guilherme", "Draft written.", "")
    with pytest.raises(BadRequestError, match="not handed over to the agent that holds it"):
        service.handoff_task(collaborator, "sign", "support-bot", "a", "b")
    with pytest.raises(BadRequestError, match="unknown agent 'stranger'"):
        service.handoff_task(collaborator, "sign", "stranger", "a", "b")


def test_the_listing_answers_what_a_board_shows(service: BrainService, owner: Agent):
    service.write_note(owner, "renewal", "workstream", WORKSTREAM, fields={"status": "active"})
    service.create_task(owner, "first", "First task", workstream="renewal", assignee="support-bot")
    service.create_task(owner, "second", "Second task", workstream="renewal")
    service.create_task(owner, "third", "Third task")
    service.update_task(owner, "third", status="done", note="Done right away.")

    board = service.list_tasks()

    # Most recently changed first, then by id; the finished task is left out.
    assert [task["id"] for task in board["tasks"]] == ["first", "second"]
    assert board["count"] == 2
    assert board["truncated"] is False
    assert board["workstreams"] == {
        "renewal": {
            "id": "renewal",
            "type": "workstream",
            "title": "Renewal with Acme",
            "path": "workstreams/active/renewal.md",
            "status": "active",
        }
    }
    assert [task["id"] for task in service.list_tasks(assignee="support-bot")["tasks"]] == ["first"]
    assert [task["id"] for task in service.list_tasks(workstream="renewal")["tasks"]] == [
        "first",
        "second",
    ]
    finished = service.list_tasks(status="done,dropped")
    assert ([task["id"] for task in finished["tasks"]], finished["workstreams"]) == (["third"], {})
    assert len(service.list_tasks(status="all")["tasks"]) == 3
    assert service.list_tasks(limit=1)["truncated"] is True
    with pytest.raises(BadRequestError, match="unknown status 'later'"):
        service.list_tasks(status="later")


def test_a_task_points_to_an_existing_workstream_and_agent(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", ACME)

    with pytest.raises(BadRequestError, match="'nowhere' does not exist"):
        service.create_task(owner, "sign", "Sign", workstream="nowhere")
    with pytest.raises(BadRequestError, match="'acme' does not exist"):
        service.create_task(owner, "sign", "Sign", workstream="acme")
    with pytest.raises(BadRequestError, match="unknown agent 'stranger'"):
        service.create_task(owner, "sign", "Sign", assignee="stranger")
    with pytest.raises(BadRequestError, match="invalid due date"):
        service.create_task(owner, "sign", "Sign", due="tomorrow")
    with pytest.raises(BadRequestError, match="needs a title"):
        service.create_task(owner, "sign", "  ")
    with pytest.raises(BadRequestError, match="invalid task id"):
        service.create_task(owner, "Not An Id", "Sign")

    service.create_task(owner, "sign", "Sign", assignee="guilherme")
    with pytest.raises(ConflictError, match="already exists"):
        service.create_task(owner, "sign", "Sign again")
    with pytest.raises(BadRequestError, match="nothing to change"):
        service.update_task(owner, "sign", status="open")


def test_the_state_of_a_task_changes_only_through_the_task_operations(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.create_task(owner, "sign", "Sign the contract")
    service.update_task(owner, "sign", status="doing")

    with pytest.raises(InvalidContentError) as exc:
        service.write_note(owner, "new-task", "task", "# A task")
    assert exc.value.details[0]["code"] == "task-operation"
    with pytest.raises(InvalidContentError) as exc:
        service.write_note(owner, "sign", "task", "# Sign the contract", fields={"status": "done"})
    assert exc.value.details[0]["code"] == "task-operation"
    with pytest.raises(InvalidContentError):
        service.write_note(owner, "sign", "fact", "# Sign the contract")

    # Replacing the text keeps the state of the task as it is.
    replaced = service.write_note(owner, "sign", "task", "# Sign the contract\n\nMore text.")
    assert replaced["note"]["frontmatter"]["status"] == "doing"
    assert replaced["note"]["frontmatter"]["assignee"] == "guilherme"


def test_the_context_shows_the_tasks_of_the_agent_and_of_its_workstream(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(owner, "renewal", "workstream", WORKSTREAM, fields={"status": "active"})
    service.create_task(owner, "first", "First task", workstream="renewal")
    service.create_task(owner, "second", "Second task", workstream="renewal", assignee="guilherme")

    context = service.get_context("renewal", agent=owner)

    assert context["agent"] == {"id": "guilherme", "role": "owner"}
    assert [task["id"] for task in context["open_tasks"]] == ["second"]
    assert context["active_workstreams"] == [
        {
            "id": "renewal",
            "type": "workstream",
            "title": "Renewal with Acme",
            "path": "workstreams/active/renewal.md",
            "open_tasks": 2,
            "state_date": "2026-12-03",
            "changes_since_state": 0,
            "state_behind": False,
        }
    ]
    assert [task["id"] for task in context["task"]["open_tasks"]] == ["first", "second"]
    assert context["task"]["task"] is None
    assert service.get_context("first", agent=collaborator)["task"]["task"]["id"] == "first"


def test_the_linter_reports_a_task_that_disagrees_with_its_state(
    service: BrainService, owner: Agent, base_root: Path
):
    service.write_note(owner, "renewal", "workstream", WORKSTREAM, fields={"status": "active"})
    service.create_task(owner, "sign", "Sign the contract", workstream="renewal")
    assert service.lint()["issues"] == []

    (base_root / "workstreams" / "completed").mkdir(parents=True, exist_ok=True)
    (base_root / "workstreams" / "tasks" / "orphan.md").write_text(
        "---\nid: orphan\ntype: task\nstatus: done\naliases: []\nauthor: guilherme\n---\n"
        "# Orphan\n",
        encoding="utf-8",
    )
    (base_root / "workstreams" / "active" / "renewal.md").rename(
        base_root / "workstreams" / "completed" / "renewal.md"
    )

    messages = [issue["message"] for issue in service.lint()["issues"]]

    assert any("finished but has no closing date" in message for message in messages)
    assert any("workstream [[renewal]] is completed" in message for message in messages)


def test_the_linter_warns_about_an_old_large_finished_task(service: BrainService, base_root: Path):
    body = "# Old task\n\n" + ("Operational log. " * 80)
    tasks_dir = base_root / "workstreams" / "tasks"
    tasks_dir.mkdir(parents=True)
    (tasks_dir / "old-task.md").write_text(
        "---\n"
        "id: old-task\n"
        "type: task\n"
        "status: done\n"
        "aliases: []\n"
        "author: guilherme\n"
        "closed: 2026-11-20\n"
        "---\n" + body,
        encoding="utf-8",
    )

    issues = service.lint()["issues"]

    assert any(
        issue["code"] == "task-triage" and issue["path"] == "workstreams/tasks/old-task.md"
        for issue in issues
    )


def test_the_linter_keeps_recent_or_short_finished_tasks_out_of_triage(
    service: BrainService, base_root: Path
):
    tasks_dir = base_root / "workstreams" / "tasks"
    tasks_dir.mkdir(parents=True)
    large_body = "# Recent task\n\n" + ("Recent log. " * 100)
    for task_id, closed, body in (
        ("recent-task", "2026-11-28", large_body),
        ("short-task", "2026-11-20", "# Short task\n\nDone."),
    ):
        (tasks_dir / f"{task_id}.md").write_text(
            "---\n"
            f"id: {task_id}\n"
            "type: task\n"
            "status: done\n"
            "aliases: []\n"
            "author: guilherme\n"
            f"closed: {closed}\n"
            "---\n" + body,
            encoding="utf-8",
        )

    assert not any(issue["code"] == "task-triage" for issue in service.lint()["issues"])


def _old_large_task(base_root: Path, closed: str = "2026-11-20") -> None:
    tasks_dir = base_root / "workstreams" / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    (tasks_dir / "old-task.md").write_text(
        "---\nid: old-task\ntype: task\nstatus: done\naliases: []\n"
        f"author: guilherme\nassignee: guilherme\nclosed: {closed}\n---\n"
        "# Old task\n\n" + ("Operational log. " * 80),
        encoding="utf-8",
    )


def _triage_flagged(service: BrainService) -> bool:
    return any(issue["code"] == "task-triage" for issue in service.lint()["issues"])


def test_a_triaged_task_leaves_the_triage_list(
    service: BrainService, owner: Agent, base_root: Path
):
    _old_large_task(base_root)
    assert _triage_flagged(service)

    answer = service.update_task(owner, "old-task", triaged="2026-12-01")

    assert answer["task"]["triaged"] == "2026-12-01"
    assert "triaged: none → 2026-12-01" in answer["entry"]
    assert not _triage_flagged(service)


def test_a_triage_older_than_the_closing_day_does_not_count(service: BrainService, base_root: Path):
    # Triaged, then reopened and closed again: the triage was of another task.
    _old_large_task(base_root, closed="2026-11-20")
    path = base_root / "workstreams" / "tasks" / "old-task.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "closed: 2026-11-20", "closed: 2026-11-20\ntriaged: 2026-11-10"
        ),
        encoding="utf-8",
    )

    assert _triage_flagged(service)


def test_only_a_done_task_is_triaged_and_never_in_the_future(
    service: BrainService, owner: Agent, base_root: Path
):
    _old_large_task(base_root)
    with pytest.raises(BadRequestError, match="has not come yet"):
        service.update_task(owner, "old-task", triaged="2099-01-01")
    with pytest.raises(BadRequestError, match="invalid triaged"):
        service.update_task(owner, "old-task", triaged="ontem")
    with pytest.raises(BadRequestError, match="only a task that is done"):
        service.update_task(owner, "old-task", status="open", triaged="2026-12-01")


# -- Over REST ---------------------------------------------------------------


async def test_tasks_feed_a_board_over_rest(client: httpx.AsyncClient):
    await client.put(
        "/v1/notes/renewal",
        json={"type": "workstream", "body": WORKSTREAM, "fields": {"status": "active"}},
    )

    created = await client.post(
        "/v1/tasks", json={"id": "sign", "title": "Sign the contract", "workstream": "renewal"}
    )

    assert created.status_code == 201
    assert (created.json()["task"]["status"], created.json()["task"]["assignee"]) == ("open", None)
    duplicate = await client.post("/v1/tasks", json={"id": "sign", "title": "Sign the contract"})
    assert duplicate.status_code == 409
    stranger = await client.post(
        "/v1/tasks", json={"id": "other", "title": "Other", "assignee": "stranger"}
    )
    assert stranger.status_code == 400

    taken = await client.patch(
        "/v1/tasks/sign",
        json={"status": "doing", "note": "Starting."},
        headers={"Authorization": "Bearer collaborator-token-0123456789"},
    )
    assert taken.status_code == 200
    assert taken.json()["task"]["assignee"] == "support-bot"
    refused = await client.patch(
        "/v1/tasks/sign",
        json={"status": "done", "note": "Done."},
        headers={"Authorization": ""},
    )
    assert refused.status_code == 401

    handed = await client.post(
        "/v1/tasks/sign/handoff",
        json={"to": "guilherme", "done": "Draft written.", "next": "Review it."},
        headers={"Authorization": "Bearer collaborator-token-0123456789"},
    )

    assert handed.status_code == 201
    assert handed.json()["handoff"]["to"] == "guilherme"
    board = await client.get("/v1/tasks")
    assert [(task["id"], task["status"], task["assignee"]) for task in board.json()["tasks"]] == [
        ("sign", "open", "guilherme")
    ]
    mine = await client.get("/v1/tasks", params={"assignee": "support-bot"})
    assert mine.json()["tasks"] == []
    context = await client.get("/v1/context", params={"task": "sign"})
    assert context.json()["open_tasks"][0]["id"] == "sign"
    assert context.json()["task"]["task"]["id"] == "sign"


def test_a_task_can_be_declared_under_a_persona_and_listed_by_it(
    service: BrainService, owner: Agent
):
    service.create_task(owner, "ads", "Post the ads", persona="marketing")
    service.create_task(owner, "books", "Close the books", persona="finance")
    service.create_task(owner, "tidy", "Tidy up")

    assert service.read_note("ads")["frontmatter"]["persona"] == "marketing"
    assert [task["id"] for task in service.list_tasks(persona="marketing")["tasks"]] == ["ads"]
    # A task without a persona is listed as having none.
    tidy = service.list_tasks()["tasks"][2]
    assert (tidy["id"], tidy["persona"]) == ("tidy", None)
    # An empty persona is no filter, as an empty assignee is.
    assert len(service.list_tasks(persona="")["tasks"]) == 3


def test_the_persona_of_a_task_changes_through_the_task_operations(
    service: BrainService, owner: Agent
):
    service.create_task(owner, "ads", "Post the ads")

    changed = service.update_task(owner, "ads", persona=" marketing ")

    assert changed["task"]["persona"] == "marketing"
    assert changed["entry"] == f"- {STAMP} persona: none → marketing (guilherme)"
    with pytest.raises(BadRequestError, match="nothing to change"):
        service.update_task(owner, "ads", persona="marketing")

    removed = service.update_task(owner, "ads", persona="", note="Finance took it.")

    assert removed["task"]["persona"] is None
    assert removed["entry"] == (
        f"- {STAMP} persona: marketing → none — Finance took it. (guilherme)"
    )
    assert "persona" not in service.read_note("ads")["frontmatter"]

    with pytest.raises(BadRequestError, match="invalid persona"):
        service.create_task(owner, "books", "Close the books", persona="two\nlines")
    with pytest.raises(BadRequestError, match="invalid persona"):
        service.update_task(owner, "ads", persona="a" * 121)


def test_the_persona_of_a_task_changes_only_through_the_task_operations(
    service: BrainService, owner: Agent
):
    service.create_task(owner, "ads", "Post the ads", persona="marketing")

    with pytest.raises(InvalidContentError) as exc:
        service.write_note(
            owner, "ads", "task", "# Post the ads\n\nLater.", fields={"persona": "finance"}
        )
    assert exc.value.details[0]["code"] == "task-operation"

    # Replacing the text of a task keeps its persona, as it keeps its state.
    service.write_note(owner, "ads", "task", "# Post the ads\n\nLater.")
    assert service.read_note("ads")["frontmatter"]["persona"] == "marketing"


# -- Setting a task aside ---------------------------------------------------------


def test_a_task_can_be_set_aside_until_a_day_and_brought_back(service: BrainService, owner: Agent):
    created = service.create_task(owner, "renew", "Renew", defer_until="2026-12-08")
    assert created["task"]["defer_until"] == "2026-12-08"
    assert created["task"]["status"] == "open"

    moved = service.update_task(owner, "renew", defer_until="2026-12-10")
    assert moved["task"]["defer_until"] == "2026-12-10"
    assert "defer_until: 2026-12-08 → 2026-12-10" in moved["entry"]

    back = service.update_task(owner, "renew", defer_until="")
    assert back["task"]["defer_until"] is None
    assert "defer_until: 2026-12-10 → none" in back["entry"]


def test_a_task_set_aside_is_still_listed_with_its_day(service: BrainService, owner: Agent):
    service.create_task(owner, "renew", "Renew", assignee="guilherme", defer_until="2026-12-08")

    listed = service.list_tasks()["tasks"]
    context = service.get_context(agent=owner)

    assert [task["defer_until"] for task in listed] == ["2026-12-08"]
    assert [task["defer_until"] for task in context["open_tasks"] if task["id"] == "renew"] == [
        "2026-12-08"
    ]


def test_a_task_is_not_set_aside_to_a_day_already_gone(service: BrainService, owner: Agent):
    with pytest.raises(BadRequestError, match="already passed"):
        service.create_task(owner, "renew", "Renew", defer_until="2026-12-02")
    with pytest.raises(BadRequestError, match="invalid defer_until"):
        service.create_task(owner, "renew", "Renew", defer_until="next week")

    today = service.create_task(owner, "renew", "Renew", defer_until="2026-12-03")
    assert today["task"]["defer_until"] == "2026-12-03"


def test_finishing_a_task_ends_its_deferral(service: BrainService, owner: Agent):
    service.create_task(owner, "renew", "Renew", defer_until="2026-12-08")

    done = service.update_task(owner, "renew", status="dropped", note="Not needed.")

    assert done["task"]["defer_until"] is None
    assert "defer_until: 2026-12-08 → none" in done["entry"]


def test_a_note_or_a_triage_on_a_finished_task_keeps_its_closing_day(
    service: BrainService, owner: Agent, base_root: Path
):
    """Production, 2026-12-14: a triage moved `closed` from 2026-12-03 to the day of the triage."""
    _old_large_task(base_root, closed="2026-11-20")

    triaged = service.update_task(owner, "old-task", triaged="2026-12-01")
    noted = service.update_task(owner, "old-task", note="Checked again.")

    assert triaged["task"]["closed"] == "2026-11-20"
    assert noted["task"]["closed"] == "2026-11-20"
    assert "closed:" not in triaged["entry"]


def test_finishing_a_task_again_sets_the_closing_day(
    service: BrainService, owner: Agent, base_root: Path
):
    _old_large_task(base_root, closed="2026-11-20")

    reopened = service.update_task(owner, "old-task", status="doing")
    finished = service.update_task(owner, "old-task", status="done", note="Done again.")

    assert reopened["task"]["closed"] is None
    assert finished["task"]["closed"] == "2026-12-03"


def test_the_curator_corrects_the_closing_day_with_a_note(
    service: BrainService, curator: Agent, collaborator: Agent, base_root: Path
):
    _old_large_task(base_root, closed="2026-12-02")

    with pytest.raises(BadRequestError, match="note"):
        service.update_task(curator, "old-task", closed="2026-11-20")
    with pytest.raises(BadRequestError, match="not come yet"):
        service.update_task(curator, "old-task", closed="2099-01-01", note="Wrong day.")
    with pytest.raises(PermissionDeniedError):
        service.update_task(collaborator, "old-task", closed="2026-11-20", note="Wrong day.")

    fixed = service.update_task(
        curator, "old-task", closed="2026-11-20", note="Restored after the triage moved it."
    )

    assert fixed["task"]["closed"] == "2026-11-20"
    assert fixed["task"]["status"] == "done"
    assert "closed: 2026-12-02 → 2026-11-20" in fixed["entry"]


def test_an_open_task_has_no_closing_day_to_correct(service: BrainService, owner: Agent):
    service.create_task(owner, "still-open", "Still open")

    with pytest.raises(BadRequestError, match="finished"):
        service.update_task(owner, "still-open", closed="2026-11-20", note="No.")
