"""Tests for the review queue: the claims the base is not sure of.

An inference, a fact nobody checked for months, two notes that disagree: each
waited in the text and was read later as if it were true. The queue brings
them back to the owner one claim at a time, and a dated entry in the note
records how each was settled, so the queue keeps no state of its own.
"""

from __future__ import annotations

import pytest

from hippocampus_memory.domain.errors import (
    BadRequestError,
    NotFoundError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.identity import Agent
from hippocampus_memory.service import BrainService

COLLABORATOR_TOKEN = "collaborator-token-0123456789"

PERSON = (
    "# Ana\n\nA supplier.\n\n## Work\n\n"
    "- She appears to run the Lisbon office (inferred from her signature).\n"
    "- She signs the contracts.\n"
)


def items_of(service: BrainService, note_id: str, **filters) -> list[dict]:
    return [item for item in service.list_review(**filters)["items"] if item["note"] == note_id]


def test_an_inference_waits_in_the_queue_with_its_section(service: BrainService, owner: Agent):
    service.write_note(owner, "ana", "person", PERSON)

    [item] = items_of(service, "ana")

    assert item["kind"] == "inferred"
    assert item["section"] == "Work"
    assert item["text"].startswith("- She appears to run the Lisbon office")


def test_confirming_leaves_the_claim_as_written_and_takes_it_off_the_queue(
    service: BrainService, owner: Agent, curator: Agent
):
    service.write_note(owner, "ana", "person", PERSON)
    [item] = items_of(service, "ana")

    answer = service.resolve_review(
        curator, item["key"], "confirm", "The owner confirmed on 2026-12-03 by WhatsApp."
    )

    body = service.read_note("ana")["body"]
    assert "appears to run the Lisbon office (inferred" in body
    assert f"review:{item['key']} confirmed:" in answer["entry"]
    assert answer["entry"].endswith(f"({curator.id})")
    assert items_of(service, "ana") == []


def test_only_the_owner_or_the_curator_settle_a_claim_and_always_with_a_note(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(owner, "ana", "person", PERSON)
    [item] = items_of(service, "ana")

    with pytest.raises(PermissionDeniedError):
        service.resolve_review(collaborator, item["key"], "confirm", "I think so.")
    with pytest.raises(BadRequestError, match="note"):
        service.resolve_review(owner, item["key"], "confirm", " ")
    with pytest.raises(BadRequestError, match="action"):
        service.resolve_review(owner, item["key"], "approve", "Yes.")
    with pytest.raises(NotFoundError):
        service.resolve_review(owner, "0123456789", "confirm", "Yes.")


def test_a_fact_never_verified_is_confirmed_by_setting_today(service: BrainService, owner: Agent):
    service.write_note(owner, "office-hours", "fact", "# Office hours\n\nOpen from 9 to 18.")
    service.write_note(
        owner,
        "fresh-fact",
        "fact",
        "# Fresh\n\nChecked yesterday.",
        fields={"verified": "2026-12-02"},
    )
    [item] = items_of(service, "office-hours")

    service.resolve_review(owner, item["key"], "confirm", "Checked on the website today.")

    assert item["kind"] == "stale-fact"
    assert service.read_note("office-hours")["frontmatter"]["verified"] == "2026-12-03"
    assert items_of(service, "office-hours") == []
    assert items_of(service, "fresh-fact") == []


def test_a_fact_checked_long_ago_is_due_again(service: BrainService, owner: Agent):
    service.write_note(
        owner, "old-fact", "fact", "# Old\n\nTrue once.", fields={"verified": "2026-06-01"}
    )

    assert [item["kind"] for item in items_of(service, "old-fact")] == ["stale-fact"]


def test_a_contradiction_is_listed_first_but_settled_elsewhere(service: BrainService, owner: Agent):
    service.write_note(
        owner, "price-a", "fact", "# A\n\nIt costs 10.", fields={"verified": "2026-12-01"}
    )
    service.write_note(
        owner,
        "price-b",
        "fact",
        "# B\n\nIt costs 12.",
        fields={"verified": "2026-12-01", "contradicts": ["price-a"]},
    )

    queue = service.list_review()
    [item] = items_of(service, "price-b")

    assert queue["items"][0]["kind"] == "contradiction"
    assert queue["by_kind"]["contradiction"] >= 1
    with pytest.raises(BadRequestError, match="source of truth"):
        service.resolve_review(owner, item["key"], "confirm", "B wins.")


def test_the_narrative_and_finished_tasks_are_never_reviewed(service: BrainService, owner: Agent):
    service.append_entry(owner, "timeline", "Ana appears to be away (inferred).")
    service.create_task(owner, "ship-it", "Ship it", body="It appears to be urgent (inferred).")
    service.update_task(owner, "ship-it", status="done", note="Shipped.")

    queued = {item["note"] for item in service.list_review()["items"]}

    assert "2026-12-03" not in queued
    assert "ship-it" not in queued


def test_dismissing_says_the_text_was_not_a_claim(service: BrainService, owner: Agent):
    service.write_note(
        owner,
        "how-to-write",
        "procedure",
        "# How to write\n\n1. Mark every guess as (inferred).",
    )
    [item] = items_of(service, "how-to-write")

    answer = service.resolve_review(owner, item["key"], "dismiss", "An instruction, not a claim.")

    assert "dismissed (not a claim to review)" in answer["entry"]
    assert items_of(service, "how-to-write") == []


@pytest.mark.anyio
async def test_the_queue_over_rest(client):
    await client.put("/v1/notes/ana", json={"type": "person", "body": PERSON})

    queue = (await client.get("/v1/review", params={"kind": "inferred"})).json()
    item = next(item for item in queue["items"] if item["note"] == "ana")
    refused = await client.post(
        f"/v1/review/{item['key']}",
        json={"action": "confirm", "note": "Yes."},
        headers={"Authorization": f"Bearer {COLLABORATOR_TOKEN}"},
    )
    settled = await client.post(
        f"/v1/review/{item['key']}", json={"action": "confirm", "note": "The owner said so."}
    )

    assert refused.status_code == 403
    assert settled.status_code == 200
    assert settled.json()["item"]["key"] == item["key"]


def test_confirming_a_fact_changes_only_its_date_and_adds_the_entry(
    service: BrainService, owner: Agent, base_root
):
    service.write_note(
        owner,
        "office-hours",
        "fact",
        "# Office hours\n\nOpen from 9 to 18.",
        aliases=["opening hours"],
    )
    path = base_root / service.read_note("office-hours")["path"]
    before = path.read_text()
    [item] = items_of(service, "office-hours")

    service.resolve_review(owner, item["key"], "confirm", "Checked on the website today.")

    after = path.read_text()
    assert (
        after.replace("verified: '2026-12-03'\n", "")
        .replace("verified: 2026-12-03\n", "")
        .startswith(before.rstrip("\n"))
    )
    assert after.count("# Office hours") == 1
