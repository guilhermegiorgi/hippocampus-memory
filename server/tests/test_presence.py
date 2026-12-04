"""Tests for presence: which sessions are working right now.

Presence is the one thing the service keeps that is not written anywhere. It
exists so that a board can say "somebody is at this", which a task cannot: a
task says what there is to do, not whether anybody is doing it this minute.
Everything here guards one of two promises — that it leaves the base alone,
and that it goes away by itself.
"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import NOW
from hippocampus_memory.domain.errors import BadRequestError
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.service import BrainService

ONE = "/srv/acme"
OTHER = "/srv/beta"


def beat(key: str = "window-1", **fields: object) -> dict[str, object]:
    """One session as a publisher sends it."""
    return {"key": key, "state": "busy", **fields}


def at(service: BrainService, seconds: int) -> None:
    """Move the service's clock forward."""
    service.clock = FixedClock(NOW + dt.timedelta(seconds=seconds))


def test_a_session_is_published_and_read_back(service: BrainService, collaborator: Agent):
    published = service.publish_presence(
        collaborator, [beat(scope=ONE, persona="script", task="paint-it", label="painting")]
    )

    listed = service.list_presence()
    assert [s["key"] for s in listed["sessions"]] == ["window-1"]
    session = listed["sessions"][0]
    assert (session["agent"], session["state"], session["scope"]) == (
        collaborator.id,
        "busy",
        ONE,
    )
    assert (session["persona"], session["task"], session["label"]) == (
        "script",
        "paint-it",
        "painting",
    )
    assert published["count"] == 1


def test_a_reader_is_told_when_a_record_dies_and_by_which_clock(
    service: BrainService, collaborator: Agent
):
    """A board on another machine must not have to trust its own clock."""
    service.publish_presence(collaborator, [beat()])

    listed = service.list_presence()
    session = listed["sessions"][0]
    assert session["seen_at"] == NOW.astimezone(dt.UTC).isoformat(timespec="seconds")
    assert session["expires_at"] == (NOW + dt.timedelta(seconds=listed["seconds"])).astimezone(
        dt.UTC
    ).isoformat(timespec="seconds")
    assert listed["now"] == session["seen_at"]


def test_a_session_that_stops_publishing_disappears_on_its_own(
    service: BrainService, collaborator: Agent
):
    """Nobody has to remember to close a window.

    A session ends when its process dies, which is exactly the moment it
    cannot tell anyone. So the record has to die of silence.
    """
    service.publish_presence(collaborator, [beat()])
    seconds = service.limits.presence_seconds

    at(service, seconds - 1)
    assert service.list_presence()["count"] == 1
    at(service, seconds + 1)
    assert service.list_presence()["count"] == 0


def test_renewing_keeps_a_session_alive(service: BrainService, collaborator: Agent):
    service.publish_presence(collaborator, [beat()])
    seconds = service.limits.presence_seconds

    at(service, seconds - 10)
    service.publish_presence(collaborator, [beat()])
    at(service, seconds + 10)

    assert service.list_presence()["count"] == 1


def test_one_publisher_never_erases_the_sessions_of_another(
    service: BrainService, collaborator: Agent
):
    """The reason records are merged rather than replaced.

    One token may have more than one publisher: the program that runs the
    windows, and a person checking by hand. A publisher that replaced the
    whole set of its agent would blank the other's work until its next beat —
    the same mistake as a session marking every message read.
    """
    service.publish_presence(collaborator, [beat("window-1", scope=ONE)])
    service.publish_presence(collaborator, [beat("window-2", scope=OTHER)])

    assert [s["key"] for s in service.list_presence()["sessions"]] == ["window-1", "window-2"]


def test_an_agent_publishes_its_own_sessions_and_no_one_else_s(
    service: BrainService, owner: Agent, collaborator: Agent
):
    """The identity comes from the token; the body is not asked about it."""
    service.publish_presence(collaborator, [beat(**{"agent": owner.id})])

    assert [s["agent"] for s in service.list_presence()["sessions"]] == [collaborator.id]


def test_a_session_says_what_kind_of_agent_runs_it(service: BrainService, collaborator: Agent):
    """One program may run sessions of several kinds on a single token.

    The agent comes from that token and is the same for all of them, so
    without this a board could not tell one engine from another.
    """
    service.publish_presence(
        collaborator,
        [beat("window-1", engine="claude"), beat("window-2", engine="Codex")],
    )

    listed = service.list_presence()

    assert [s["engine"] for s in listed["sessions"]] == ["claude", "codex"]
    assert {s["agent"] for s in listed["sessions"]} == {collaborator.id}, (
        "the token still says who published"
    )


def test_an_engine_that_is_not_a_plain_name_is_refused(service: BrainService, collaborator: Agent):
    """A reader groups by it, so it stays a name and not a sentence."""
    with pytest.raises(BadRequestError, match="lowercase letters"):
        service.publish_presence(collaborator, [beat(engine="Claude Code 2.1")])


def test_a_project_is_asked_for_and_finds_a_session_in_a_subfolder(
    service: BrainService, collaborator: Agent
):
    service.publish_presence(
        collaborator,
        [beat("window-1", scope=f"{ONE}/server"), beat("window-2", scope=OTHER)],
    )

    listed = service.list_presence(scope=ONE)

    assert [s["key"] for s in listed["sessions"]] == ["window-1"]
    assert listed["scope"] == ONE


def test_every_problem_in_a_call_is_listed_and_nothing_is_published(
    service: BrainService, collaborator: Agent
):
    """Half a board is worse than an error on it."""
    with pytest.raises(BadRequestError) as refusal:
        service.publish_presence(
            collaborator,
            [beat("window-1"), {"key": "", "state": "sleeping"}],
        )

    message = str(refusal.value)
    assert "key is required" in message
    assert "state must be one of" in message
    assert service.list_presence()["count"] == 0


def test_two_sessions_cannot_share_a_key(service: BrainService, collaborator: Agent):
    """The key is what tells two windows of one agent apart."""
    with pytest.raises(BadRequestError, match="share a key"):
        service.publish_presence(collaborator, [beat("window-1"), beat("window-1")])


def test_a_label_that_looks_like_a_credential_is_refused(
    service: BrainService, collaborator: Agent
):
    """Every agent reads a label, and it is the kind of field people paste into."""
    with pytest.raises(BadRequestError, match="credential"):
        service.publish_presence(
            collaborator, [beat(label="exporting AKIAIOSFODNN7EXAMPLE to the bucket")]
        )


def test_presence_is_not_storage(service: BrainService, collaborator: Agent):
    """Refused rather than trimmed: an agent over this is using it as a database."""
    cap = service.limits.max_sessions
    with pytest.raises(BadRequestError, match="above the"):
        service.publish_presence(collaborator, [beat(f"window-{n}") for n in range(cap + 1)])

    service.publish_presence(collaborator, [beat(f"window-{n}") for n in range(cap)])
    with pytest.raises(BadRequestError, match="above the"):
        service.publish_presence(collaborator, [beat("one-too-many")])


def test_a_long_label_is_refused(service: BrainService, collaborator: Agent):
    cap = service.limits.max_presence_characters
    with pytest.raises(BadRequestError, match="longer than"):
        service.publish_presence(collaborator, [beat(label="x" * (cap + 1))])


def test_a_task_is_kept_as_text_and_never_looked_up(service: BrainService, collaborator: Agent):
    """Presence must not touch the base, so the id is not resolved.

    It is checked for shape only, the way a scope is: a window may well be
    working on a task this service has not scanned yet.
    """
    service.publish_presence(collaborator, [beat(task="a-task-that-does-not-exist")])
    assert service.list_presence()["sessions"][0]["task"] == "a-task-that-does-not-exist"

    with pytest.raises(BadRequestError, match="is not the id of a task"):
        service.publish_presence(collaborator, [beat("window-2", task="Not An Id")])


def test_publishing_leaves_the_base_exactly_as_it_was(service: BrainService, collaborator: Agent):
    """The promise the owner asked for, checked literally.

    He asked for this to stay out of the base and off the file structure. So:
    no commit, no file changed, nothing new to the lint, and the same notes as
    before.
    """
    commits: list[str] = []
    service.on_commit(commits.append)
    root = service.base.root
    before = {path: path.read_bytes() for path in sorted(root.rglob("*.md"))}
    issues_before = service.lint()["issues"]

    service.publish_presence(collaborator, [beat(scope=ONE, label="working")])

    assert commits == []
    assert {path: path.read_bytes() for path in sorted(root.rglob("*.md"))} == before
    assert service.lint()["issues"] == issues_before
    assert service.list_presence()["count"] == 1, "and it really was published"


# -- Over REST, which is how it is actually published ------------------------------


@pytest.mark.anyio
async def test_presence_is_published_and_read_back_over_rest(client):
    put = await client.put(
        "/v1/presence",
        json={"sessions": [{"key": "window-1", "state": "busy", "scope": ONE}]},
    )
    assert put.status_code == 200
    assert [s["key"] for s in put.json()["sessions"]] == ["window-1"]

    listed = await client.get("/v1/presence")
    assert [s["key"] for s in listed.json()["sessions"]] == ["window-1"]
    assert listed.json()["sessions"][0]["expires_at"] > listed.json()["now"]

    narrowed = await client.get("/v1/presence", params={"scope": OTHER})
    assert narrowed.json()["sessions"] == []


@pytest.mark.anyio
async def test_a_board_sees_every_session_and_not_only_its_own_project(client):
    """The one place where the scope header is deliberately ignored.

    Tasks and messages are narrowed by the project of the calling session. A
    board is a session like any other and has a project of its own, so doing
    the same here would show it nothing but itself — the opposite of what it
    is for.
    """
    await client.put(
        "/v1/presence",
        json={"sessions": [{"key": "window-1", "state": "busy", "scope": ONE}]},
        headers={"X-Hippocampus-Scope": ONE},
    )

    board = await client.get("/v1/presence", headers={"X-Hippocampus-Scope": OTHER})

    assert [s["key"] for s in board.json()["sessions"]] == ["window-1"]
    assert board.json()["scope"] is None


@pytest.mark.anyio
async def test_a_refused_publish_says_everything_that_is_wrong(client):
    refused = await client.put(
        "/v1/presence",
        json={"sessions": [{"key": "window-1", "state": "sleeping"}]},
    )

    assert refused.status_code == 400
    assert "state must be one of" in refused.json()["error"]["message"]
    listed = await client.get("/v1/presence")
    assert listed.json()["count"] == 0
