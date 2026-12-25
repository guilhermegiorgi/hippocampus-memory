"""The State of a workstream follows the work, and what is left behind is said.

The clock of the service is fixed on 2026-12-03, 14:05 in the base's timezone.
"""

import datetime as dt
import json

import pytest
from fastmcp import Client

from hippocampus_memory.api.identity import RequestIdentity, acting_as
from hippocampus_memory.api.mcp import build_mcp
from hippocampus_memory.domain.errors import (
    BadRequestError,
    InvalidContentError,
    NotFoundError,
)
from hippocampus_memory.domain.notes import render_note
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.rules.state import latest_state, place_state, state_blocks

NOW = dt.datetime(2026, 12, 3, 18, 5, tzinfo=dt.UTC)
AS_COLLABORATOR = {"Authorization": "Bearer collaborator-token-0123456789"}
PROJECT = "/demo/dispatch"
OTHER = "/demo/billing"

ROLLOUT = """\
# Rollout

Take the new dispatch to every branch.

**State (2026-11-20):** Drafted, waiting for review.

**Open:** the review, by the owner.

Thread: [[index]].
"""


@pytest.fixture
def write(base_root):
    """Write a note straight to the base, as an older session would have left it."""

    def _write(path, kind, body, **fields):
        target = base_root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            render_note(target.stem, kind, {"aliases": [], "author": "atlas", **fields}, body),
            encoding="utf-8",
        )

    return _write


@pytest.fixture
def rollout(write):
    """A workstream the curator created, with one State and a thread after it."""
    write(
        "workstreams/active/rollout.md",
        "workstream",
        ROLLOUT,
        status="active",
        repos=[PROJECT],
    )


def task(write, task_id, status="doing", updated="2026-12-01 09:00", **fields):
    write(
        f"workstreams/tasks/{task_id}.md",
        "task",
        f"# {task_id}\n\nSomething to do.",
        status=status,
        opened="2026-11-20",
        updated=updated,
        **fields,
    )


def at(service, day, hour=18):
    """Move the clock of the service."""
    service.clock = FixedClock(dt.datetime(2026, 12, day, hour, 5, tzinfo=dt.UTC))


def kinds(items):
    return [item["kind"] for item in items]


# -- Reading a State ---------------------------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        "**State (2026-12-01):** Ready.",
        "**State (2026-12-01)**: Ready.",
        "### State (2026-12-01)\nReady.",
        "State (2026-12-01): Ready.",
        "**State (2026-12-01, after the review):** Ready.",
        "- 2026-12-01 10:00 State (2026-12-01): Ready.",
        "- 2026-12-01 10:00 **State (2026-12-01):** Ready.",
    ],
)
def test_a_state_is_found_in_every_form_agents_write_it(written):
    found = latest_state(f"# Rollout\n\nWhat it is.\n\n{written}\n\n**Open:** nothing.")

    assert found.date == "2026-12-01"
    assert found.text.startswith("Ready.")
    assert "nothing" not in found.text


def test_a_word_that_only_looks_like_a_state_is_not_one():
    assert state_blocks("# A\n\nThe State (2026-12-01) is told below.") == []
    assert state_blocks("# A\n\n**State (2026-13-45):** No such day.") == []


def test_the_latest_state_wins_wherever_it_is_in_the_note():
    body = "# A\n\n**State (2026-12-01):** Old.\n\n**State (2026-12-02):** New."

    assert latest_state(body).text == "New."
    assert latest_state(body.replace("12-01", "12-09")).text == "Old."


# -- Writing a State ---------------------------------------------------------------


def test_any_agent_updates_the_state_of_a_note_it_did_not_write(service, collaborator, rollout):
    written = service.update_state(
        collaborator,
        "rollout",
        "Reviewed and live in two branches.",
        next="Take it to the third branch (support-bot)",
        open="The invoice layout, with the owner",
        source="deploy log",
    )

    assert written["workstream"] == "rollout"
    assert written["commit"]
    assert written["replaced"] is None
    assert written["state"] == {
        "date": "2026-12-03",
        "time": "14:05",
        "text": "Reviewed and live in two branches. (support-bot; deploy log)",
        "next": "Take it to the third branch (support-bot)",
        "open": "The invoice layout, with the owner",
    }
    note = service.read_note("rollout")
    assert note["body"].strip() == (
        "# Rollout\n\n"
        "Take the new dispatch to every branch.\n\n"
        "**State (2026-12-03 14:05):** Reviewed and live in two branches."
        " (support-bot; deploy log)\n"
        "- Next: Take it to the third branch (support-bot)\n"
        "- Open: The invoice layout, with the owner\n\n"
        "**State (2026-11-20):** Drafted, waiting for review.\n\n"
        "**Open:** the review, by the owner.\n\n"
        "Thread: [[index]]."
    )
    # It stays the note of whoever created it, with the fields it had.
    assert note["frontmatter"]["author"] == "atlas"
    assert note["frontmatter"]["status"] == "active"
    assert note["frontmatter"]["repos"] == [PROJECT]


def test_the_state_of_the_same_agent_and_day_becomes_an_entry(service, collaborator, rollout):
    at(service, 3, 12)
    service.update_state(collaborator, "rollout", "Half way.", next="Finish")
    at(service, 3, 18)
    written = service.update_state(collaborator, "rollout", "Finished.")

    earlier = "- 2026-12-03 08:05 State: Half way. (support-bot) — Next: Finish"
    assert written["replaced"] == earlier
    body = service.read_note("rollout")["body"]
    assert [block.date for block in state_blocks(body)] == ["2026-12-03", "2026-11-20"]
    assert latest_state(body).next is None
    assert body.rstrip().endswith("Thread: [[index]].\n\n" + earlier)
    # What was said before is history, and does not leave the new State behind.
    [stream] = service.get_project_context("rollout")["workstreams"]
    assert stream["state_behind"] is False
    at(service, 3, 19)
    service.update_state(collaborator, "rollout", "Finished:\n- one\n- two")
    at(service, 3, 20)
    service.update_state(collaborator, "rollout", "Closed.")
    assert service.read_note("rollout")["body"].rstrip().endswith(
        earlier
        + "\n- 2026-12-03 14:05 State: Finished. (support-bot)"
        + "\n- 2026-12-03 15:05 State: Finished: - one - two (support-bot)"
    )


def test_the_state_of_another_agent_or_of_another_day_is_kept(
    service, owner, collaborator, rollout
):
    service.update_state(collaborator, "rollout", "First.")
    assert service.update_state(owner, "rollout", "Second.")["replaced"] is None
    # Somebody else wrote in between, so this one is a new block too.
    assert service.update_state(collaborator, "rollout", "Third.")["replaced"] is None
    at(service, 4)
    assert service.update_state(collaborator, "rollout", "Fourth.")["replaced"] is None

    texts = [block.text for block in state_blocks(service.read_note("rollout")["body"])]
    assert texts == [
        "Fourth. (support-bot)",
        "Third. (support-bot)",
        "Second. (guilherme)",
        "First. (support-bot)",
        "Drafted, waiting for review.",
    ]


def test_the_first_state_goes_below_the_definition(service, collaborator, write):
    write(
        "workstreams/active/bare.md",
        "workstream",
        "# Bare\n\nWhat it is.\n\n- 2026-12-01 10:00 Started. (atlas)\n",
        status="active",
    )
    service.update_state(collaborator, "bare", "Under way.")

    assert service.read_note("bare")["body"].strip() == (
        "# Bare\n\nWhat it is.\n\n**State (2026-12-03 14:05):** Under way. (support-bot)\n\n"
        "- 2026-12-01 10:00 Started. (atlas)"
    )


@pytest.mark.parametrize("body", ["# A", "# A\n\nWhat it is.", "# A\n\n- 2026-12-01 10:00 x (a)"])
def test_placing_a_state_never_loses_text(body):
    block = "**State (2026-12-03 14:05):** Now. (b)"
    placed, replaced = place_state(body, block, "b", "2026-12-03")

    assert replaced is None
    assert latest_state(placed).text == "Now. (b)"
    for line in filter(None, body.splitlines()):
        assert line in placed


def test_a_state_of_several_lines_is_one_block(service, collaborator, rollout):
    service.update_state(collaborator, "rollout", "Live:\n\n- branch one\n- branch two\n")

    found = latest_state(service.read_note("rollout")["body"])
    assert found.text == "Live:\n- branch one\n- branch two (support-bot)"


def test_a_state_that_is_not_one_is_refused(service, collaborator, rollout, write):
    write("entities/orgs/acme.md", "org", "# Acme\n\nA client.")
    for wrong in ("", "   ", "x" * 1501, "## Heading\nText", "Fine\n**Open:** more"):
        with pytest.raises(BadRequestError):
            service.update_state(collaborator, "rollout", wrong)
    with pytest.raises(BadRequestError, match="next"):
        service.update_state(collaborator, "rollout", "Fine", next="x" * 601)
    with pytest.raises(BadRequestError, match="not a workstream"):
        service.update_state(collaborator, "acme", "Fine")
    with pytest.raises(NotFoundError):
        service.update_state(collaborator, "nothing", "Fine")
    with pytest.raises(InvalidContentError):
        service.update_state(collaborator, "rollout", "See [[nowhere]].")

    assert service.read_note("rollout")["body"].strip() == ROLLOUT.strip()


def test_a_credential_never_enters_through_the_state(service, collaborator, rollout):
    secret = "ghp_" + "a1B2" * 9
    for fields in ({"state": f"Token {secret}"}, {"state": "Fine", "next": f"Use {secret}"}):
        with pytest.raises(InvalidContentError):
            service.update_state(collaborator, "rollout", **fields)


def test_the_project_of_a_workstream_is_added_and_never_removed(service, collaborator, rollout):
    assert service.update_state(collaborator, "rollout", "One.")["repos"] == [PROJECT]
    # A folder inside a project it already names adds nothing.
    inside = service.update_state(collaborator, "rollout", "Two.", repo=f"{PROJECT}/api")
    assert inside["repos"] == [PROJECT]
    added = service.update_state(collaborator, "rollout", "Three.", repo=OTHER)
    assert added["repos"] == [PROJECT, OTHER]
    assert service.read_note("rollout")["frontmatter"]["repos"] == [PROJECT, OTHER]
    with pytest.raises(BadRequestError):
        service.update_state(collaborator, "rollout", "Four.", repo="two\nlines")


def test_the_state_is_on_the_feed_of_changes(service, owner, collaborator, rollout):
    cursor = service.list_changes(owner)["next_cursor"]
    service.update_state(collaborator, "rollout", "Live.")

    [change] = service.list_changes(owner, cursor)["changes"]
    assert (change["id"], change["title"], change["agent"]) == (
        "rollout",
        "State: Live.",
        "support-bot",
    )
    assert change["scopes"] == [PROJECT]


# -- While working -----------------------------------------------------------------


def test_a_write_says_when_it_leaves_the_state_behind(service, collaborator, rollout):
    written = service.append_entry(collaborator, "rollout", "Deployed to the first branch.")

    [item] = written["follow_up"]
    assert (item["kind"], item["id"]) == ("state-behind", "rollout")
    assert "2026-11-20" in item["message"]
    assert "update_state" in item["message"]

    assert service.update_state(collaborator, "rollout", "In one branch.")["follow_up"] == []
    # The State was just written: a few more entries of the same day follow from it.
    at(service, 3, 19)
    quiet = [service.append_entry(collaborator, "rollout", f"Step {n}.") for n in range(4)]
    assert [answer["follow_up"] for answer in quiet] == [[], [], [], []]
    assert kinds(service.append_entry(collaborator, "rollout", "Step 5.")["follow_up"]) == [
        "state-behind"
    ]


def test_a_task_moves_the_workstream_it_belongs_to(service, collaborator, rollout):
    created = service.create_task(collaborator, "third-branch", "Third", workstream="rollout")
    assert kinds(created["follow_up"]) == ["state-behind"]

    service.update_state(collaborator, "rollout", "Third branch planned.")
    at(service, 4)
    moved = service.update_task(collaborator, "third-branch", status="doing")
    assert kinds(moved["follow_up"]) == ["state-behind"]
    handed = service.handoff_task(collaborator, "third-branch", "guilherme", "Half.", "The rest.")
    assert [item["id"] for item in handed["follow_up"]] == ["rollout"]


def test_the_timeline_follows_the_workstreams_it_links_to(service, collaborator, rollout):
    service.append_entry(collaborator, "rollout", "Deployed.")

    assert service.append_entry(collaborator, "timeline", "Lunch.")["follow_up"] == []
    linked = service.append_entry(collaborator, "timeline", "Deployed [[rollout]].")
    assert [item["id"] for item in linked["follow_up"]] == ["rollout"]


def test_what_the_curator_tidies_does_not_move_the_work(service, curator, rollout):
    written = service.append_entry(curator, "rollout", "Title made shorter.")

    assert written["follow_up"] == []


def test_a_closed_workstream_asks_for_nothing(service, collaborator, write):
    write("workstreams/completed/past.md", "workstream", ROLLOUT, status="completed")

    assert service.append_entry(collaborator, "past", "A late note.")["follow_up"] == []


def test_a_decision_names_the_tasks_it_may_change(service, collaborator, rollout, write):
    task(write, "record-video", workstream="rollout", assignee="support-bot")
    task(write, "finished", status="done", workstream="rollout", closed="2026-12-01")
    task(write, "elsewhere", assignee="support-bot")

    written = service.write_note(
        collaborator,
        "launch-cancelled",
        "decision",
        "# The launch is cancelled\n\nThe owner cancelled it for [[rollout]].",
    )

    [item] = [item for item in written["follow_up"] if item["kind"] == "tasks-to-check"]
    assert item["id"] == "rollout"
    assert "record-video" in item["message"]
    assert "finished" not in item["message"].split(":")[1].split(".")[0]
    assert "elsewhere" not in item["message"]
    # A continuous record of decisions grows by entries, and those decide too.
    added = service.append_entry(collaborator, "launch-cancelled", "Nor will it be postponed.")
    assert "tasks-to-check" in kinds(added["follow_up"])


def test_a_note_that_decides_nothing_asks_for_nothing(service, collaborator, rollout, write):
    task(write, "record-video", workstream="rollout")

    written = service.write_note(
        collaborator, "acme", "org", "# Acme\n\nA client of [[rollout]]."
    )
    assert written["follow_up"] == []


def test_a_task_is_put_in_a_workstream_and_taken_out(service, collaborator, rollout):
    service.create_task(collaborator, "loose", "Loose", assignee="support-bot")

    put = service.update_task(collaborator, "loose", workstream="rollout")
    assert put["task"]["workstream"] == "rollout"
    assert "workstream: none → rollout" in put["entry"]
    assert service.update_task(collaborator, "loose", workstream="")["task"]["workstream"] is None
    with pytest.raises(BadRequestError):
        service.update_task(collaborator, "loose", workstream="nothing")


# -- Before working ----------------------------------------------------------------


def test_the_context_says_what_was_left_behind_in_the_project(
    service, owner, collaborator, rollout, write
):
    task(write, "stopped", updated="2026-11-29 09:00", workstream="rollout", assignee="support-bot")
    task(write, "nobodys", "open", "2026-11-22 09:00", workstream="rollout")
    task(write, "of-another", updated="2026-11-22 09:00", workstream="rollout", assignee="atlas")
    task(write, "recent", updated="2026-12-02 09:00", workstream="rollout", assignee="support-bot")
    service.append_entry(collaborator, "rollout", "Deployed.")
    at(service, 1, 12)
    service.send_message(owner, "support-bot", "The launch is off.")
    at(service, 3)
    service.send_message(owner, "support-bot", "Just sent.")

    attention = service.get_context(agent=collaborator, scope=PROJECT)["attention"]

    assert [(item["kind"], item["id"]) for item in attention["items"]] == [
        ("state-behind", "rollout"),
        ("messages-unread", "inbox"),
        ("task-idle", "nobodys"),
        ("task-idle", "stopped"),
    ]
    assert attention["count"] == 4
    assert attention["items"][1]["title"] == "1 unread message"
    assert "guilherme on 2026-12-01" in attention["items"][1]["message"]
    # A message that names no project reaches every session, so none clears them all.
    assert "by its id; tell the owner about the others" in attention["items"][1]["message"]
    assert attention["elsewhere"] == []


def test_what_waits_in_another_project_is_counted_and_not_offered(
    service, owner, collaborator, rollout, write
):
    task(write, "invoice", updated="2026-11-20 09:00", scope=OTHER, assignee="support-bot")
    at(service, 1)
    for text in ("One.", "Two."):
        service.send_message(owner, "support-bot", text, scope=OTHER)
    at(service, 3, 19)

    attention = service.get_context(agent=collaborator, scope=PROJECT)["attention"]

    assert attention["items"] == []
    assert attention["elsewhere"] == [
        {
            "scope": OTHER,
            "idle_tasks": 1,
            "unread_messages": 2,
            "oldest_unread_at": "2026-12-01T14:05:00-04:00",
        }
    ]
    # In that project they are items, and this one has nothing to say.
    there = service.get_context(agent=collaborator, scope=OTHER)["attention"]
    assert kinds(there["items"]) == ["no-workstream", "messages-unread", "task-idle"]
    assert there["elsewhere"] == []


def test_a_workstream_without_repos_is_found_through_its_tasks(
    service, collaborator, write
):
    write("workstreams/active/billing.md", "workstream", ROLLOUT, status="active")
    write("workstreams/active/unrelated.md", "workstream", ROLLOUT, status="active")
    service.append_entry(collaborator, "unrelated", "Moved.")
    service.create_task(
        collaborator, "invoice", "Invoice", workstream="billing", scope=OTHER
    )

    attention = service.get_context(agent=collaborator, scope=OTHER)["attention"]
    assert [(item["kind"], item["id"]) for item in attention["items"]] == [
        ("state-behind", "billing")
    ]


def test_a_task_that_waits_on_purpose_is_left_alone(service, collaborator, write):
    old = "2026-11-20 09:00"
    task(write, "deferred", updated=old, assignee="support-bot", defer_until="2026-12-10")
    task(write, "back", updated=old, assignee="support-bot", defer_until="2026-12-01")
    task(write, "late", updated="2026-12-03 09:00", assignee="support-bot", due="2026-12-02")

    items = service.get_context(agent=collaborator)["attention"]["items"]
    assert [item["id"] for item in items] == ["back", "late"]
    assert "due on 2026-12-02" in items[1]["message"]


def test_the_list_of_what_is_behind_is_short_and_says_how_long_it_is(
    service, collaborator, write
):
    for number in range(14):
        task(write, f"old-{number:02}", updated="2026-11-20 09:00", assignee="support-bot")

    attention = service.get_context(agent=collaborator)["attention"]
    assert len(attention["items"]) == 10
    assert attention["count"] == 14


def test_a_context_without_an_agent_has_nothing_to_settle(service, rollout):
    assert "attention" not in service.get_context()


def test_the_summaries_say_how_current_each_state_is(service, collaborator, rollout):
    [before] = service.get_context(agent=collaborator)["active_workstreams"]
    assert (before["state_date"], before["changes_since_state"], before["state_behind"]) == (
        "2026-11-20",
        0,
        False,
    )
    service.append_entry(collaborator, "rollout", "Deployed.")

    [after] = service.get_context(agent=collaborator)["active_workstreams"]
    assert (after["changes_since_state"], after["state_behind"]) == (1, True)
    [stream] = service.get_project_context("rollout")["workstreams"]
    assert stream["state_behind"] is True
    service.update_state(collaborator, "rollout", "Deployed.", next="Watch it")
    [stream] = service.get_project_context("rollout")["workstreams"]
    assert stream["state_behind"] is False
    assert (stream["state"]["date"], stream["state"]["next"]) == ("2026-12-03", "Watch it")


# -- The check of the base ---------------------------------------------------------


def test_lint_points_at_what_no_session_opened_again(service, collaborator, rollout, write):
    task(write, "stopped", updated="2026-11-20 09:00", workstream="rollout")
    write(
        "workstreams/active/piled.md",
        "workstream",
        "# Piled\n\nWhat it is.\n\n"
        + "\n\n".join(f"**State (2026-11-{day}):** Day {day}." for day in range(10, 16)),
        status="active",
    )
    service.append_entry(collaborator, "rollout", "Deployed.")

    # The lint reads the day of the machine, so only what cannot move with it is checked.
    found = {
        (issue["code"], issue["path"].rsplit("/", 1)[-1]) for issue in service.lint()["issues"]
    }
    assert ("state-behind", "rollout.md") in found
    assert ("state-blocks", "piled.md") in found
    assert ("task-idle", "stopped.md") in found
    assert ("missing-state", "rollout.md") not in found


# -- The transports ----------------------------------------------------------------


@pytest.mark.anyio
async def test_the_state_goes_through_rest(client, rollout):
    entry = await client.post(
        "/v1/entries", json={"target": "rollout", "text": "Deployed."}, headers=AS_COLLABORATOR
    )
    assert entry.status_code == 201
    assert kinds(entry.json()["follow_up"]) == ["state-behind"]

    headers = {**AS_COLLABORATOR, "X-Hippocampus-Scope": PROJECT}
    context = (await client.get("/v1/context", headers=headers)).json()
    assert kinds(context["attention"]["items"]) == ["state-behind"]
    assert context["active_workstreams"][0]["state_behind"] is True

    written = await client.post(
        "/v1/workstreams/rollout/state",
        json={"state": "Live.", "next": "Watch it", "repo": OTHER},
        headers=AS_COLLABORATOR,
    )
    assert written.status_code == 201
    assert written.json()["state"]["text"] == "Live. (support-bot)"
    assert written.json()["repos"] == [PROJECT, OTHER]

    context = (await client.get("/v1/context", headers=headers)).json()
    assert context["attention"] == {"items": [], "count": 0, "elsewhere": []}
    snapshot = (await client.get("/v1/projects/rollout/context", headers=headers)).json()
    assert snapshot["workstreams"][0]["state"]["next"] == "Watch it"

    empty = await client.post("/v1/workstreams/rollout/state", json={"state": ""})
    assert empty.status_code == 422
    missing = await client.post("/v1/workstreams/nothing/state", json={"state": "Live."})
    assert missing.status_code == 404


@pytest.mark.anyio
async def test_rest_answers_every_write_with_its_follow_up(client, rollout):
    created = await client.post(
        "/v1/tasks", json={"id": "third", "title": "Third", "workstream": "rollout"}
    )
    changed = await client.patch("/v1/tasks/third", json={"status": "doing", "workstream": ""})
    decided = await client.put(
        "/v1/notes/off",
        json={"type": "decision", "body": "# Off\n\nCancelled. [[rollout]] [[third]]"},
    )
    handed = await client.post(
        "/v1/tasks/third/handoff", json={"to": "support-bot", "done": "Half.", "next": "Rest."}
    )

    assert kinds(created.json()["follow_up"]) == ["state-behind"]
    assert changed.json()["follow_up"] == []
    assert changed.json()["task"]["workstream"] is None
    assert kinds(decided.json()["follow_up"]) == ["tasks-to-check"]
    assert handed.json()["follow_up"] == []


@pytest.mark.anyio
async def test_the_state_goes_through_mcp(service, collaborator, rollout):
    async with Client(build_mcp(service, RequestIdentity(None))) as mcp:
        with acting_as(collaborator):
            entry = await mcp.call_tool("append_entry", {"target": "rollout", "text": "Deployed."})
            written = await mcp.call_tool(
                "update_state", {"workstream_id": "rollout", "state": "Live.", "open": "None"}
            )
            context = await mcp.call_tool("get_context", {})

    assert kinds(json.loads(entry.content[0].text)["follow_up"]) == ["state-behind"]
    assert json.loads(written.content[0].text)["state"]["open"] == "None"
    assert json.loads(context.content[0].text)["attention"]["items"] == []
