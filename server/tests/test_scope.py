"""Tests for routing by project, when one token runs several sessions.

The failure these exist to prevent happened for real: two sessions shared a
token, one read the list of tasks, saw work assigned to the other as its own
and offered to start it.
"""

from __future__ import annotations

import pytest

from hippocampus_memory.domain.errors import BadRequestError, PermissionDeniedError
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.rules.scope import matches_any, normalize_scope, scopes_match
from hippocampus_memory.service import BrainService

ONE = "/srv/acme"
OTHER = "/srv/beta"


def test_a_scope_is_compared_as_text_and_never_resolved():
    """The service runs far from the machines whose paths these are."""
    assert normalize_scope("/srv/acme/") == "/srv/acme"
    assert normalize_scope("  /srv/acme  ") == "/srv/acme"
    assert normalize_scope("") is None
    assert normalize_scope(None) is None
    # A path that exists nowhere is still a perfectly good scope.
    assert normalize_scope("/nowhere/at/all") == "/nowhere/at/all"


def test_a_session_inside_a_project_is_working_on_that_project():
    """A session opens in a subfolder as often as at the root.

    The match runs both ways on purpose: the bias is towards showing, because
    a scope that hides work is worse than one that shows a little extra.
    """
    assert scopes_match(ONE, ONE)
    assert scopes_match(ONE, "/srv/acme/server")
    assert scopes_match("/srv/acme/server", ONE)
    # A shared prefix that is not a whole segment is a different project.
    assert not scopes_match(ONE, "/srv/acme-old")
    assert not scopes_match(ONE, OTHER)
    assert not scopes_match(ONE, None)
    assert matches_any(ONE, [OTHER, "/srv/acme/server"])
    assert not matches_any(ONE, [])


def plan(service: BrainService, agent: Agent, note_id: str, repos: list[str]) -> None:
    """Open a workstream that declares which projects it is about."""
    service.write_note(
        agent,
        note_id,
        "workstream",
        f"# {note_id}\n\nWork.\n\n**State (2026-12-03):** running.",
        fields={"status": "active", "repos": repos},
    )


def test_a_task_assigned_by_an_agent_that_knows_no_paths_still_reaches_its_session(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """This is the incident, replayed.

    The agent that assigns work is often not the one that does it, and may
    send no scope at all: a curator assigning a task knows roles, not paths.
    The task takes the projects of its workstream, so it reaches the session
    that is actually in that project, and only that one.
    """
    plan(service, owner, "acme-rollout", [ONE])
    plan(service, owner, "beta-rollout", [OTHER])
    service.create_task(
        owner, "ship-acme", "Ship it", workstream="acme-rollout", assignee=collaborator.id
    )
    service.create_task(
        owner, "ship-beta", "Ship the other", workstream="beta-rollout", assignee=collaborator.id
    )

    here = service.list_tasks(scope=ONE)
    there = service.list_tasks(scope=OTHER)

    assert [task["id"] for task in here["tasks"]] == ["ship-acme"]
    assert [task["id"] for task in here["other_scopes"]] == ["ship-beta"]
    assert [task["id"] for task in there["tasks"]] == ["ship-beta"]
    assert here["scope"] == ONE


def test_a_task_of_its_own_project_outranks_the_project_of_its_workstream(
    service: BrainService, owner: Agent
):
    """A workstream may span projects, and one task belong to just one."""
    plan(service, owner, "acme-rollout", [ONE, OTHER])
    service.create_task(owner, "both", "Touches both", workstream="acme-rollout")
    service.create_task(owner, "just-one", "Only here", workstream="acme-rollout", scope=OTHER)

    listed = service.list_tasks(scope=ONE)

    assert [task["id"] for task in listed["tasks"]] == ["both"]
    assert [task["id"] for task in listed["other_scopes"]] == ["just-one"]


def test_work_that_names_no_project_is_shown_to_every_session(service: BrainService, owner: Agent):
    """It was never addressed, so it is for whoever picks it up.

    Filtering it out would hide, from every session, the work that nobody has
    claimed — the opposite of what routing is for.
    """
    service.create_task(owner, "loose", "Anyone can take this")

    assert [task["id"] for task in service.list_tasks(scope=ONE)["tasks"]] == ["loose"]
    assert [task["id"] for task in service.list_tasks(scope=OTHER)["tasks"]] == ["loose"]


def test_a_session_that_declares_no_project_sees_everything_as_before(
    service: BrainService, owner: Agent
):
    """Nothing changes for a client that sends no header."""
    plan(service, owner, "acme-rollout", [ONE])
    service.create_task(owner, "ship-acme", "Ship it", workstream="acme-rollout")
    service.create_task(owner, "loose", "Anyone can take this")

    listed = service.list_tasks()

    assert sorted(task["id"] for task in listed["tasks"]) == ["loose", "ship-acme"]
    assert "other_scopes" not in listed


def test_a_message_reaches_the_session_it_is_about(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """The sender says which project, because its own is not the reader's."""
    service.send_message(owner, collaborator.id, "About the first.", scope=ONE)
    service.send_message(owner, collaborator.id, "About the other.", scope=OTHER)
    service.send_message(owner, collaborator.id, "About nothing in particular.")

    listed = service.list_inbox(collaborator, scope=ONE)

    assert [message["body"] for message in listed["messages"]] == [
        "About the first.",
        "About nothing in particular.",
    ]
    assert [message["body"] for message in listed["other_scopes"]] == ["About the other."]
    assert (listed["unread"], listed["unread_here"]) == (3, 2)


def test_marking_everything_read_never_swallows_another_session_s_message(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """Without this, the scope would make the loss it exists to prevent.

    A session that was shown two of three messages and marks "all" as read
    would bury the third for the session that had not seen it yet.
    """
    service.send_message(owner, collaborator.id, "About the first.", scope=ONE)
    service.send_message(owner, collaborator.id, "About the other.", scope=OTHER)

    service.mark_messages_read(collaborator, scope=ONE)

    left = service.list_inbox(collaborator, scope=OTHER)
    assert [message["body"] for message in left["messages"]] == ["About the other."]
    assert left["unread"] == 1


def test_a_message_named_by_id_is_marked_read_whatever_the_session(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """Asking for one by id is having seen it."""
    sent = service.send_message(owner, collaborator.id, "About the other.", scope=OTHER)

    service.mark_messages_read(collaborator, [sent["message"]["id"]], scope=ONE)

    assert service.list_inbox(collaborator)["unread"] == 0


def test_the_context_a_session_reads_first_holds_its_own_work(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """`open_tasks` is where the session that misread the list was looking."""
    plan(service, owner, "acme-rollout", [ONE])
    plan(service, owner, "beta-rollout", [OTHER])
    service.create_task(
        owner, "ship-acme", "Ship it", workstream="acme-rollout", assignee=collaborator.id
    )
    service.create_task(
        owner, "ship-beta", "Ship the other", workstream="beta-rollout", assignee=collaborator.id
    )

    context = service.get_context(agent=collaborator, scope=ONE)

    assert [task["id"] for task in context["open_tasks"]] == ["ship-acme"]
    assert [task["id"] for task in context["other_scopes"]] == ["ship-beta"]


def test_a_scope_that_is_not_a_scope_is_refused(service: BrainService, owner: Agent):
    """A misconfigured client should be loud, not quietly unrouted."""
    with pytest.raises(Exception, match="scope"):
        service.create_task(owner, "bad", "Bad", scope="two\nlines")


def test_what_a_workstream_says_about_itself_outranks_where_the_task_was_typed(
    service: BrainService, owner: Agent
):
    """Otherwise the incident comes back by another road.

    A session working in one project opens a task in a workstream that belongs
    to another: a dashboard pane filing work for the service it watches. If
    the window it was typed in won, the task would be stamped with the wrong
    project and reach the wrong session — and, being the task's own scope, it
    would outrank the workstream for good.
    """
    plan(service, owner, "acme-rollout", [ONE])

    service.create_task(
        owner, "filed-elsewhere", "File it", workstream="acme-rollout", session_scope=OTHER
    )

    listed = service.list_tasks(scope=ONE)
    assert [task["id"] for task in listed["tasks"]] == ["filed-elsewhere"]
    assert service.list_tasks(scope=OTHER)["other_scopes"][0]["id"] == "filed-elsewhere"


def test_the_project_of_the_session_is_used_when_nothing_better_says_otherwise(
    service: BrainService, owner: Agent
):
    """A task with no workstream, or one that declares no repos, has no other signal."""
    plan(service, owner, "silent-plan", [])

    service.create_task(owner, "standalone", "On its own", session_scope=ONE)
    service.create_task(
        owner, "no-repos", "In a quiet plan", workstream="silent-plan", session_scope=ONE
    )

    here = {task["id"] for task in service.list_tasks(scope=ONE)["tasks"]}
    assert here == {"standalone", "no-repos"}
    assert [task["id"] for task in service.list_tasks(scope=OTHER)["other_scopes"]] == [
        "no-repos",
        "standalone",
    ]


def test_what_the_caller_states_outranks_everything(service: BrainService, owner: Agent):
    """The explicit scope is the one place where the caller overrules the workstream."""
    plan(service, owner, "acme-rollout", [ONE])

    service.create_task(
        owner, "stated", "Stated", workstream="acme-rollout", scope=OTHER, session_scope=ONE
    )

    assert [task["id"] for task in service.list_tasks(scope=OTHER)["tasks"]] == ["stated"]


# -- Addressing a task that already exists ----------------------------------------


def test_the_agent_holding_a_task_can_say_which_project_it_belongs_to(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """Without this there is no way to address a task that already exists.

    A task takes the projects of its workstream, and a workstream that spans
    none — or spans several — leaves its tasks visible to every session. The
    project is written on the workstream, not on the task, so the only way to
    settle one task is to say so on the task itself.
    """
    service.create_task(owner, "paint-it", "Paint it", assignee=collaborator.id)
    assert [task["id"] for task in service.list_tasks(scope=OTHER)["tasks"]] == ["paint-it"]

    service.update_task(collaborator, "paint-it", scope=ONE)

    here = service.list_tasks(scope=ONE)
    there = service.list_tasks(scope=OTHER)
    assert [task["id"] for task in here["tasks"]] == ["paint-it"]
    assert [task["id"] for task in there["tasks"]] == []
    assert [task["id"] for task in there["other_scopes"]] == ["paint-it"]


def test_the_change_of_project_is_written_on_the_task_like_every_other_change(
    service: BrainService, owner: Agent
):
    """A task is a record of who did what: a silent change of address is not one."""
    service.create_task(owner, "paint-it", "Paint it")

    written = service.update_task(owner, "paint-it", scope=ONE)

    assert f"scope: none → {ONE}" in written["entry"]
    assert service.read_note("paint-it")["frontmatter"]["scope"] == ONE


def test_an_empty_project_puts_the_task_back_under_its_workstream(
    service: BrainService, owner: Agent
):
    """Addressing a task to the wrong project must be undoable.

    With its own project gone the task follows its workstream again, which is
    where it started: nothing is stranded by a mistake.
    """
    plan(service, owner, "acme-rollout", [ONE])
    service.create_task(owner, "ship-acme", "Ship it", workstream="acme-rollout", scope=OTHER)
    assert [task["id"] for task in service.list_tasks(scope=ONE)["tasks"]] == []

    service.update_task(owner, "ship-acme", scope="")

    assert [task["id"] for task in service.list_tasks(scope=ONE)["tasks"]] == ["ship-acme"]
    assert [task["id"] for task in service.list_tasks(scope=OTHER)["other_scopes"]] == ["ship-acme"]


def test_an_agent_that_does_not_hold_a_task_cannot_move_it_out_of_sight(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """The point of the whole feature, turned against it.

    Changing the project of a task is how it is hidden from whoever holds it.
    It therefore obeys the rule that already governs status and assignee, and
    is not a wider power than those. Note what this does *not* cover: sessions
    that share a token are one agent to this check, so one of them can
    re-address the work of another. What keeps them apart is that the value is
    never read from the session's header, and that the change is written down.
    """
    service.create_task(owner, "not-yours", "Held by someone else", assignee=owner.id)

    with pytest.raises(PermissionDeniedError):
        service.update_task(collaborator, "not-yours", scope=OTHER)

    assert service.read_note("not-yours")["frontmatter"].get("scope") is None


def test_a_project_that_is_not_a_short_line_is_refused(service: BrainService, owner: Agent):
    """The shape is checked; the path itself never is."""
    service.create_task(owner, "paint-it", "Paint it")

    with pytest.raises(BadRequestError):
        service.update_task(owner, "paint-it", scope="x" * 500)


def test_a_note_on_a_task_leaves_its_project_exactly_as_it_was(service: BrainService, owner: Agent):
    """Every update rewrites the frontmatter, so silence has to mean silence.

    A scope written by hand may be a list, as ``repos`` is on a workstream.
    Reading it back as text to rewrite it would flatten it into the printed
    form of a list, and the task would quietly stop matching its project.
    """
    service.create_task(owner, "paint-it", "Paint it")
    service.write_note(
        owner,
        "paint-it",
        "task",
        "# Paint it\n\nPaint it.\n\n**Done when:** painted.",
        fields={"status": "open", "scope": [ONE, OTHER]},
    )

    service.update_task(owner, "paint-it", note="Still going.")

    assert service.read_note("paint-it")["frontmatter"]["scope"] == [ONE, OTHER]
    assert [task["id"] for task in service.list_tasks(scope=ONE)["tasks"]] == ["paint-it"]
    assert [task["id"] for task in service.list_tasks(scope=OTHER)["tasks"]] == ["paint-it"]
