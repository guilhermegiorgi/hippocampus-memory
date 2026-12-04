"""Tests for the feed of changes: what a polling agent is told since last time.

Everything here guards one promise: a reader that keeps sending the cursor
back never silently misses a change. The failures worth catching are the quiet
ones — a cursor that stands still, a page filtered to nothing that makes a
reader loop, a feed that was lost and resumes as if nothing happened — because
each of them reads, from the outside, exactly like "nothing is new".
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hippocampus_memory.domain.errors import BadRequestError, InvalidContentError
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.service import BrainService
from hippocampus_memory.storage.changes import Change, ChangeLog

ONE = "/srv/acme"
OTHER = "/srv/beta"

NOTE = "# A note\n\nSomething true about the work.\n"


def kinds(answer: dict[str, object]) -> list[str]:
    """The kind of each change in an answer, in order."""
    return [str(change["kind"]) for change in answer["changes"]]  # type: ignore[index,union-attr]


def ids(answer: dict[str, object]) -> list[str]:
    """The id of each change in an answer, in order."""
    return [str(change["id"]) for change in answer["changes"]]  # type: ignore[index,union-attr]


# -- What reaches the feed ------------------------------------------------------


def test_a_first_look_starts_at_the_present(service: BrainService, collaborator: Agent):
    service.write_note(collaborator, "old-news", "fact", NOTE)

    answer = service.list_changes(collaborator)

    assert answer["changes"] == []
    assert answer["gap"] is False


def test_each_kind_of_write_leaves_one_change(
    service: BrainService, collaborator: Agent, owner: Agent
):
    start = service.list_changes(collaborator)["next_cursor"]

    service.write_note(collaborator, "a-fact", "fact", NOTE)
    service.append_entry(collaborator, "a-fact", "something happened")
    service.append_entry(collaborator, "timeline", "something happened today")
    service.create_task(collaborator, "a-task", "Do the thing", "Done when it is done.")
    service.update_task(collaborator, "a-task", status="doing")
    # Sent by someone else: the feed shows a message to its recipient, never
    # to the agent that sent it.
    service.send_message(owner, "support-bot", "a word with you")

    answer = service.list_changes(collaborator, since=start)
    assert kinds(answer) == ["note", "entry", "entry", "task", "task", "message"]
    assert ids(answer) == [
        "a-fact",
        "a-fact",
        "2026-12-03",
        "a-task",
        "a-task",
        answer["changes"][-1]["id"],  # type: ignore[index]
    ]


def test_a_refused_write_leaves_nothing(service: BrainService, collaborator: Agent):
    start = service.list_changes(collaborator)["next_cursor"]

    with pytest.raises(InvalidContentError):
        service.write_note(collaborator, "broken", "fact", "no heading here")

    assert service.list_changes(collaborator, since=start)["changes"] == []


def test_a_task_change_carries_who_and_where_it_is_for(
    service: BrainService, collaborator: Agent, curator: Agent
):
    service.write_note(
        curator,
        "a-front",
        "workstream",
        "# A front\n\nWhat is in motion.\n",
        fields={"status": "active", "repos": [ONE]},
    )
    start = service.list_changes(collaborator)["next_cursor"]
    service.create_task(
        collaborator,
        "routed-task",
        "Route me",
        "Done when routed.",
        workstream="a-front",
        assignee="guilherme",
    )

    change = service.list_changes(collaborator, since=start)["changes"][0]
    assert change["to"] == "guilherme"
    assert change["task"] == "routed-task"
    assert change["scope"] == ONE
    assert change["scopes"] == [ONE]


def test_an_entry_on_a_task_says_which_task_it_landed_on(
    service: BrainService, collaborator: Agent
):
    service.create_task(collaborator, "a-task", "Do the thing", "Done when it is done.")
    start = service.list_changes(collaborator)["next_cursor"]

    service.append_entry(collaborator, "a-task", "halfway there")

    change = service.list_changes(collaborator, since=start)["changes"][0]
    assert change["kind"] == "entry"
    assert change["task"] == "a-task"


def test_a_message_never_carries_its_body(service: BrainService, owner: Agent):
    start = service.list_changes(owner)["next_cursor"]
    service.send_message(owner, "support-bot", "the token in the deploy was exposed")

    service.list_changes(owner, since=start)
    for change in service.list_changes(Agent("support-bot", owner.role), since=start)["changes"]:
        assert "exposed" not in str(change["title"])


def test_a_change_inside_a_workstream_names_it(
    service: BrainService, collaborator: Agent, curator: Agent
):
    """Work that lives in no repository is routed by its workstream.

    A lead, a client, a campaign: none of them has a project path, so the
    workstream is the only thing a squad can filter them by.
    """
    start = service.list_changes(collaborator)["next_cursor"]
    service.write_note(
        curator,
        "a-lead",
        "workstream",
        "# A lead\n\nA sale in motion.\n",
        fields={"status": "active"},
    )
    service.append_entry(collaborator, "a-lead", "the meeting was moved")
    service.write_note(collaborator, "lead-price", "fact", NOTE, fields={"workstream": "a-lead"})
    service.append_entry(collaborator, "lead-price", "confirmed by phone")
    service.create_task(collaborator, "call-lead", "Call", "Done.", workstream="a-lead")
    service.append_entry(collaborator, "call-lead", "no answer")

    changes = service.list_changes(collaborator, since=start)["changes"]

    assert [change["workstream"] for change in changes] == ["a-lead"] * 6


def test_a_workstream_names_its_projects_when_it_is_written(
    service: BrainService, collaborator: Agent, curator: Agent
):
    start = service.list_changes(collaborator)["next_cursor"]
    service.write_note(
        curator,
        "a-front",
        "workstream",
        "# A front\n\nWhat is in motion.\n",
        fields={"status": "active", "repos": [ONE]},
    )
    service.write_note(collaborator, "front-fact", "fact", NOTE, fields={"workstream": "a-front"})

    changes = service.list_changes(collaborator, since=start)["changes"]

    assert [change["scopes"] for change in changes] == [[ONE], [ONE]]


def test_a_note_in_no_workstream_names_none(service: BrainService, collaborator: Agent):
    start = service.list_changes(collaborator)["next_cursor"]
    service.write_note(collaborator, "a-person", "person", "# A person\n\nA contact.\n")
    service.append_entry(collaborator, "a-person", "called back")
    service.append_entry(collaborator, "timeline", "a quiet day")

    changes = service.list_changes(collaborator, since=start)["changes"]

    assert [change["workstream"] for change in changes] == [None, None, None]
    assert [change["scope"] for change in changes] == [None, None, None]


# -- Who is shown what ----------------------------------------------------------


def test_a_message_is_shown_to_its_recipient_only(
    service: BrainService, owner: Agent, collaborator: Agent
):
    start = service.list_changes(owner)["next_cursor"]
    service.send_message(owner, "support-bot", "a word with you")

    assert service.list_changes(owner, since=start)["changes"] == []
    assert kinds(service.list_changes(collaborator, since=start)) == ["message"]


def test_a_change_to_the_base_is_shown_to_everyone(
    service: BrainService, owner: Agent, collaborator: Agent
):
    start = service.list_changes(owner)["next_cursor"]
    service.write_note(collaborator, "a-fact", "fact", NOTE)

    assert kinds(service.list_changes(owner, since=start)) == ["note"]


def test_a_project_narrows_the_feed_but_keeps_what_names_none(
    service: BrainService, collaborator: Agent
):
    start = service.list_changes(collaborator)["next_cursor"]
    service.create_task(collaborator, "here", "Here", "Done.", scope=ONE)
    service.create_task(collaborator, "elsewhere", "Elsewhere", "Done.", scope=OTHER)
    service.create_task(collaborator, "nowhere", "Nowhere", "Done.")

    answer = service.list_changes(collaborator, since=start, scope=ONE)

    assert ids(answer) == ["here", "nowhere"]


def test_a_session_inside_a_project_counts_as_that_project(
    service: BrainService, collaborator: Agent
):
    start = service.list_changes(collaborator)["next_cursor"]
    service.create_task(collaborator, "here", "Here", "Done.", scope=ONE)

    assert ids(service.list_changes(collaborator, since=start, scope=f"{ONE}/server")) == ["here"]


# -- The cursor -----------------------------------------------------------------


def test_the_cursor_moves_even_when_the_page_is_filtered_to_nothing(
    service: BrainService, owner: Agent
):
    start = service.list_changes(owner)["next_cursor"]
    service.send_message(owner, "support-bot", "one")
    service.send_message(owner, "support-bot", "two")

    answer = service.list_changes(owner, since=start)

    assert answer["changes"] == []
    assert answer["scanned"] == 2
    assert answer["next_cursor"] != start


def test_the_cursor_does_not_repeat_what_was_already_read(
    service: BrainService, collaborator: Agent
):
    start = service.list_changes(collaborator)["next_cursor"]
    service.write_note(collaborator, "first", "fact", NOTE)
    first = service.list_changes(collaborator, since=start)
    service.write_note(collaborator, "second", "fact", NOTE)

    second = service.list_changes(collaborator, since=first["next_cursor"])

    assert ids(first) == ["first"]
    assert ids(second) == ["second"]
    assert service.list_changes(collaborator, since=second["next_cursor"])["changes"] == []


def test_a_page_stops_at_the_limit_and_the_rest_follows(service: BrainService, collaborator: Agent):
    start = service.list_changes(collaborator)["next_cursor"]
    for number in range(5):
        service.write_note(collaborator, f"note-{number}", "fact", NOTE)

    page = service.list_changes(collaborator, since=start, limit=2)
    rest = service.list_changes(collaborator, since=page["next_cursor"], limit=10)

    assert ids(page) == ["note-0", "note-1"]
    assert ids(rest) == ["note-2", "note-3", "note-4"]


def test_a_malformed_cursor_is_refused(service: BrainService, collaborator: Agent):
    with pytest.raises(BadRequestError):
        service.list_changes(collaborator, since="not-a-cursor")


def test_a_cursor_of_another_feed_is_answered_with_a_gap(
    service: BrainService, collaborator: Agent
):
    service.write_note(collaborator, "a-fact", "fact", NOTE)

    answer = service.list_changes(collaborator, since="deadbeef.1")

    assert answer["gap"] is True
    assert ids(answer) == ["a-fact"]


def test_a_reader_that_fell_behind_is_told_so(service: BrainService, collaborator: Agent):
    service.changes.kept = 2
    start = service.list_changes(collaborator)["next_cursor"]
    for number in range(4):
        service.write_note(collaborator, f"note-{number}", "fact", NOTE)

    answer = service.list_changes(collaborator, since=start)

    assert answer["gap"] is True
    assert ids(answer) == ["note-2", "note-3"]


# -- The file -------------------------------------------------------------------


def test_the_feed_survives_a_restart(tmp_path: Path):
    path = tmp_path / "changes.json"
    first = ChangeLog(path)
    first.record(Change(seq=0, kind="note", id="a-fact", agent="atlas", created_at="2026-12-04"))
    cursor = first.latest_cursor()

    second = ChangeLog(path)
    second.record(Change(seq=0, kind="note", id="later", agent="atlas", created_at="2026-12-04"))
    rows, _, gap = second.since(cursor, 10)

    assert second.epoch == first.epoch
    assert [row.id for row in rows] == ["later"]
    assert gap is False


def test_a_feed_made_again_does_not_resume_in_silence(tmp_path: Path):
    path = tmp_path / "changes.json"
    first = ChangeLog(path)
    first.record(Change(seq=0, kind="note", id="a-fact", agent="atlas", created_at="2026-12-04"))
    cursor = first.latest_cursor()
    path.unlink()

    second = ChangeLog(path)
    second.record(Change(seq=0, kind="note", id="later", agent="atlas", created_at="2026-12-04"))
    rows, _, gap = second.since(cursor, 10)

    assert second.epoch != first.epoch
    assert gap is True
    assert [row.id for row in rows] == ["later"]


def test_the_file_is_readable_by_its_owner_only(tmp_path: Path):
    path = tmp_path / "changes.json"
    log = ChangeLog(path)
    log.record(Change(seq=0, kind="note", id="a-fact", agent="atlas", created_at="2026-12-04"))

    assert path.stat().st_mode & 0o077 == 0


def test_a_damaged_row_is_dropped_and_the_rest_is_kept(tmp_path: Path):
    path = tmp_path / "changes.json"
    log = ChangeLog(path)
    log.record(Change(seq=0, kind="note", id="good", agent="atlas", created_at="2026-12-04"))
    text = path.read_text(encoding="utf-8").replace('"changes": [', '"changes": [{"seq": "x"}, ')
    path.write_text(text, encoding="utf-8")

    rows, _, _ = ChangeLog(path).since(None, 10)

    assert rows == []
    assert [row.id for row in ChangeLog(path).since("x.0", 10)[0]] == ["good"]


def test_the_log_never_reaches_the_base(service: BrainService, collaborator: Agent):
    service.write_note(collaborator, "a-fact", "fact", NOTE)

    assert service.find_notes("change")["hits"] == []
    assert not (service.base.root / "changes.json").exists()
