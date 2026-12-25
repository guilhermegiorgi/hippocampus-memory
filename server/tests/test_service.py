"""Tests for the service: the nine operations, independent of transport."""

import datetime as dt
from pathlib import Path

import pytest

from hippocampus_memory.domain.errors import (
    BadRequestError,
    ConflictError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.timeutil import UTC, FixedClock
from hippocampus_memory.rules.auth import Agent
from hippocampus_memory.service import BrainService

ACME = "# Acme\n\nA client."


def codes(exc: pytest.ExceptionInfo[InvalidContentError]) -> list[str]:
    """Return the issue codes listed in a rejected write."""
    return sorted(issue["code"] for issue in exc.value.details)


def renewal_body() -> str:
    return (
        "# Renewal\n\n"
        "Renew the contract with [[acme]].\n\n"
        "**State (2026-12-03):** Started.\n\n"
        "**Open:** the owner decides the price.\n"
    )


# -- Writing notes ----------------------------------------------------------


def test_a_note_is_stored_in_the_folder_of_its_type_and_committed(
    service: BrainService, owner: Agent, base_root: Path
):
    result = service.write_note(
        owner, "acme", "org", ACME, aliases=["Acme Corp"], fields={"url": "https://acme.example"}
    )

    path = base_root / "entities/orgs/acme.md"
    assert path.is_file()
    assert path.read_text(encoding="utf-8").startswith(
        "---\nid: acme\ntype: org\naliases: [Acme Corp]\nauthor: guilherme\nurl:"
    )
    assert result["commit"]
    assert result["note"]["links"] == []
    assert result["note"]["path"] == "entities/orgs/acme.md"


def test_a_replacement_keeps_the_author_who_created_the_note(
    service: BrainService, owner: Agent, curator: Agent
):
    service.write_note(owner, "acme", "org", ACME)

    result = service.write_note(curator, "acme", "org", "# Acme\n\nA client, corrected.")

    assert result["note"]["author"] == "guilherme"
    assert result["note"]["body"].strip() == "# Acme\n\nA client, corrected."


def test_a_collaborator_creates_notes_but_does_not_replace_another_agents_note(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(owner, "acme", "org", ACME)

    service.write_note(
        collaborator, "renewal", "workstream", renewal_body(), fields={"status": "active"}
    )
    with pytest.raises(PermissionDeniedError, match="created by 'guilherme'"):
        service.write_note(collaborator, "acme", "org", "# Acme\n\nRewritten.")


def test_a_collaborator_may_replace_a_note_it_created(service: BrainService, collaborator: Agent):
    service.write_note(collaborator, "acme", "org", ACME)

    result = service.write_note(collaborator, "acme", "org", "# Acme\n\nRewritten by its author.")

    assert result["note"]["body"].strip() == "# Acme\n\nRewritten by its author."


def test_only_the_curator_and_the_owner_may_change_the_type_of_a_note(
    service: BrainService, collaborator: Agent, curator: Agent, base_root: Path
):
    service.write_note(collaborator, "acme", "org", ACME)
    with pytest.raises(PermissionDeniedError, match="type or the folder"):
        service.write_note(collaborator, "acme", "project", ACME)

    service.write_note(curator, "acme", "project", ACME)

    assert (base_root / "entities/projects/acme.md").is_file()
    assert not (base_root / "entities/orgs/acme.md").exists()
    assert service.read_note("acme")["type"] == "project"


def test_only_the_curator_and_the_owner_may_close_a_workstream(
    service: BrainService, owner: Agent, collaborator: Agent, curator: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", ACME)
    service.write_note(
        collaborator, "renewal", "workstream", renewal_body(), fields={"status": "active"}
    )

    with pytest.raises(PermissionDeniedError, match="may not close"):
        service.write_note(
            collaborator,
            "renewal",
            "workstream",
            "# Renewal\n\nDone.",
            fields={"status": "completed"},
        )
    assert [item["id"] for item in service.get_context()["active_workstreams"]] == ["renewal"]

    service.write_note(
        curator, "renewal", "workstream", "# Renewal\n\nDone.", fields={"status": "completed"}
    )

    assert (base_root / "workstreams/completed/renewal.md").is_file()
    assert not (base_root / "workstreams/active/renewal.md").exists()
    assert service.get_context()["active_workstreams"] == []


def test_a_write_that_breaks_the_rules_is_rejected_with_every_issue(
    service: BrainService, owner: Agent
):
    with pytest.raises(InvalidContentError) as exc:
        service.write_note(
            owner,
            "Bad Id",
            "widget",
            "No heading. See [[nowhere]]. password: abc12345",
            fields={"author": "someone"},
        )

    assert codes(exc) == [
        "broken-link",
        "invalid-id",
        "missing-title",
        "reserved-field",
        "secret",
        "unknown-type",
    ]
    assert service.stats()["notes"] == 1, "nothing was written"


def test_a_workstream_needs_a_status(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", ACME)
    with pytest.raises(InvalidContentError) as exc:
        service.write_note(owner, "renewal", "workstream", renewal_body())

    assert codes(exc) == ["missing-field"]


def test_a_fact_can_record_when_it_was_verified(service: BrainService, owner: Agent):
    result = service.write_note(
        owner,
        "deploy-order",
        "fact",
        "# Deploy order\n\nStop, then start.",
        fields={"verified": "2026-12-03"},
    )

    assert result["note"]["frontmatter"]["verified"] == "2026-12-03"


# -- Appending entries ------------------------------------------------------


def test_an_entry_carries_the_time_the_author_and_the_source(
    service: BrainService, owner: Agent, collaborator: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", ACME)

    first = service.append_entry(collaborator, "acme", "Called to renew.", source="phone")
    second = service.append_entry(collaborator, "acme", "No answer.")

    path = base_root / "entities/orgs/acme.md"
    assert first["entry"] == "- 2026-12-03 14:05 Called to renew. (support-bot; phone)"
    assert second["entry"] == "- 2026-12-03 14:05 No answer. (support-bot)"
    assert path.read_text(encoding="utf-8").endswith(first["entry"] + "\n" + second["entry"] + "\n")
    assert first["commit"] and second["commit"] and first["commit"] != second["commit"]


def test_an_entry_is_checked_like_any_other_text(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(owner, "acme", "org", ACME)

    with pytest.raises(InvalidContentError) as exc:
        service.append_entry(collaborator, "acme", "Token: abc12345")
    assert codes(exc) == ["secret"]

    with pytest.raises(InvalidContentError) as exc:
        service.append_entry(collaborator, "acme", "See [[nowhere]].")
    assert codes(exc) == ["broken-link"]


def test_an_entry_can_go_to_the_daily_timeline(
    service: BrainService, owner: Agent, collaborator: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", ACME)

    today = service.append_entry(collaborator, "timeline", "Started the pilot → [[acme]]")
    service.append_entry(collaborator, "timeline", "Second entry.", day="2026-12-03")
    # The day was opened by the collaborator; a line by the owner still names the owner.
    service.append_entry(owner, "timeline", "Checked it.", source="observed: log", day="2026-12-03")
    earlier = service.append_entry(owner, "timeline", "Earlier that week.", day="2026-11-30")

    daily = base_root / "timeline/daily/2026-12-03.md"
    assert daily.read_text(encoding="utf-8") == (
        "---\nid: 2026-12-03\ntype: timeline-daily\naliases: []\nauthor: support-bot\n---\n"
        "\n# 2026-12-03 (Thu)\n\n"
        "- 14:05 Started the pilot → [[acme]] (support-bot)\n"
        "- 14:05 Second entry. (support-bot)\n"
        "- 14:05 Checked it. (guilherme; observed: log)\n"
    )
    assert "- 14:05 Earlier that week. (guilherme)\n" in (
        base_root / "timeline/daily/2026-11-30.md"
    ).read_text(encoding="utf-8")
    assert today["path"] == "timeline/daily/2026-12-03.md"
    assert today["author"] == "support-bot"
    assert earlier["author"] == "guilherme"


def test_an_entry_needs_text_a_known_note_and_a_valid_date(
    service: BrainService, collaborator: Agent
):
    with pytest.raises(BadRequestError, match="text is empty"):
        service.append_entry(collaborator, "acme", "   ")
    with pytest.raises(NotFoundError, match="no note has the id 'acme'"):
        service.append_entry(collaborator, "acme", "Text.")
    with pytest.raises(BadRequestError, match="invalid date"):
        service.append_entry(collaborator, "timeline", "Text.", day="2026-13-40")


# -- Handoff ----------------------------------------------------------------


def test_the_handoff_names_its_author_and_follows_the_rules(
    service: BrainService, owner: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", ACME)

    result = service.set_handoff(owner, "## Goal\n\nContinue with [[acme]].\n")

    assert base_root.joinpath("handoff.md").read_text(encoding="utf-8") == (
        "<!-- handoff written by guilherme at 2026-12-03 14:05 -->\n"
        "## Goal\n\nContinue with [[acme]].\n"
    )
    assert result["commit"]
    assert service.get_context()["handoff"].startswith("<!-- handoff written by guilherme")
    with pytest.raises(InvalidContentError) as exc:
        service.set_handoff(owner, "Continue with [[nowhere]].")
    assert codes(exc) == ["broken-link"]


# -- Reading ----------------------------------------------------------------


def test_the_context_shows_the_base_and_the_workstream_for_a_task(
    service: BrainService, owner: Agent, base_root: Path
):
    base_root.joinpath("AGENTS.md").write_text("# Guide\n", encoding="utf-8")
    service.write_note(owner, "acme", "org", ACME)
    service.write_note(owner, "renewal", "workstream", renewal_body(), fields={"status": "active"})

    context = service.get_context()

    assert context["base"] == {
        "title": "Test base",
        "owner": None,
        "language": None,
        "timezone": "America/Cuiaba",
        "curator": "atlas",
    }
    assert context["rules"].startswith("You are working on a Markdown knowledge base")
    assert context["index"] == "A base used by the tests."
    assert context["handoff"] is None
    assert context["stats"] == {"notes": 3, "by_type": {"index": 1, "org": 1, "workstream": 1}}
    assert [item["id"] for item in context["active_workstreams"]] == ["renewal"]
    assert context["task"] is None
    assert "guide" not in context

    with_task = service.get_context("renew the contract", include_guide=True)

    assert with_task["task"]["workstream"]["id"] == "renewal"
    assert with_task["task"]["related"] == [
        {
            "id": "acme",
            "type": "org",
            "title": "Acme",
            "path": "entities/orgs/acme.md",
        }
    ]
    assert with_task["guide"] == "# Guide\n"
    assert service.get_context("something never recorded")["task"] is None


def test_links_are_followed_in_both_directions(
    service: BrainService, owner: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", ACME)
    service.write_note(owner, "renewal", "workstream", renewal_body(), fields={"status": "active"})
    service.append_entry(owner, "timeline", "Started → [[acme]]")

    links = service.get_links("acme")

    assert links["outgoing"] == []
    assert [item["id"] for item in links["incoming"]] == ["2026-12-03", "renewal"]
    outgoing = service.get_links("renewal")["outgoing"]
    assert outgoing[0] == {
        "id": "acme",
        "exists": True,
        "type": "org",
        "title": "Acme",
        "path": "entities/orgs/acme.md",
    }
    with pytest.raises(NotFoundError):
        service.get_links("no-such-note")


def test_a_target_that_does_not_exist_is_marked(
    service: BrainService, owner: Agent, base_root: Path
):
    base_root.joinpath("entities/orgs").mkdir(parents=True)
    base_root.joinpath("entities/orgs/acme.md").write_text(
        "---\ntype: org\nauthor: atlas\n---\n# Acme\n\nSee [[nowhere]].\n", encoding="utf-8"
    )

    links = service.get_links("acme")

    assert links["outgoing"] == [{"id": "nowhere", "exists": False}]


def test_the_timeline_covers_a_period_and_can_be_filtered_by_a_note(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.write_note(owner, "acme", "org", ACME)
    service.write_note(owner, "portal", "project", "# Portal\n\nA project.")
    service.append_entry(collaborator, "timeline", "Called [[acme]].", day="2026-12-01")
    service.append_entry(collaborator, "timeline", "Deployed [[portal]].", day="2026-12-03")
    service.append_entry(collaborator, "timeline", "Renewed [[acme]].", day="2026-12-03")
    service.append_entry(collaborator, "timeline", "Before the period.", day="2026-11-30")

    period = service.get_timeline("2026-12-01", "2026-12-31")

    assert (period["from"], period["to"], period["count"], period["truncated"]) == (
        "2026-12-01",
        "2026-12-31",
        3,
        False,
    )
    assert [day["date"] for day in period["days"]] == ["2026-12-01", "2026-12-03"]
    assert period["days"][1]["entries"] == [
        {
            "time": "14:05",
            "end": None,
            "text": "Deployed [[portal]]. (support-bot)",
            "links": ["portal"],
        },
        {
            "time": "14:05",
            "end": None,
            "text": "Renewed [[acme]]. (support-bot)",
            "links": ["acme"],
        },
    ]

    about = service.get_timeline("2026-12-01", "2026-12-31", about="acme")
    assert [entry["text"] for day in about["days"] for entry in day["entries"]] == [
        "Called [[acme]]. (support-bot)",
        "Renewed [[acme]]. (support-bot)",
    ]

    limited = service.get_timeline("2026-12-01", "2026-12-31", limit=2)
    assert (limited["count"], limited["truncated"]) == (2, True)

    # Without dates the period is the week ending today.
    assert (service.get_timeline()["from"], service.get_timeline()["to"]) == (
        "2026-11-27",
        "2026-12-03",
    )


def test_the_timeline_rejects_impossible_periods(service: BrainService):
    with pytest.raises(BadRequestError):
        service.get_timeline("2026-13-01")
    with pytest.raises(BadRequestError, match="after the end date"):
        service.get_timeline("2026-12-03", "2026-12-01")


def test_search_ranks_the_relevant_notes_first(service: BrainService, owner: Agent):
    service.write_note(owner, "acme", "org", ACME)
    service.write_note(owner, "zeta", "org", "# Zeta\n\nAnother client.")

    result = service.find_notes("acme")

    assert [hit["id"] for hit in result["hits"]] == ["acme"]
    assert service.find_notes("client", "decision")["hits"] == []
    with pytest.raises(BadRequestError, match="unknown type 'widget'"):
        service.find_notes("client", "widget")


def test_notes_changed_outside_the_service_are_seen(
    service: BrainService, owner: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", ACME)

    path = base_root / "entities/orgs/acme.md"
    path.write_text(
        "---\ntype: org\nauthor: atlas\n---\n# Acme\n\nEdited by hand.\n", encoding="utf-8"
    )

    assert service.read_note("acme")["author"] == "atlas"
    assert [hit["id"] for hit in service.find_notes("hand")["hits"]] == ["acme"]


def test_the_size_warning_tells_a_note_that_grew_from_one_that_accumulates(
    service: BrainService, owner: Agent
):
    """`note-large` is only worth reading if it means something is wrong.

    A workstream of 12 KB is the guide's own example of legitimate growth,
    while a person of 6 KB is two subjects in one note. Before, both were
    reported, and the warning fired on a quarter of a real base.
    """
    long_history = "\n".join(f"- 2026-01-{day:02d} something happened." for day in range(1, 29))
    service.write_note(
        owner,
        "renewal",
        "workstream",
        f"# Renewal\n\nContract renewal.\n\n**State (2026-01-31):** running.\n\n{long_history * 9}",
        fields={"status": "active"},
    )
    service.write_note(owner, "ana", "person", f"# Ana\n\nA contact.\n\n{long_history * 3}")

    reported = {
        issue["path"] for issue in service.lint()["issues"] if issue["code"] == "note-large"
    }

    assert "entities/people/ana.md" in reported
    assert "workstreams/active/renewal.md" not in reported


def test_a_note_that_accumulates_is_still_reported_once_it_is_far_too_large(
    service: BrainService, owner: Agent
):
    """The high reference size is a higher bar, not the warning switched off.

    Past it, the guide's answer is to summarize the oldest state blocks, and
    the message says so instead of asking for a split by subject.
    """
    bulk = "- 2026-01-01 something happened, at some length, with a reason.\n" * 700
    service.write_note(
        owner,
        "renewal",
        "workstream",
        f"# Renewal\n\nContract renewal.\n\n**State (2026-01-31):** running.\n\n{bulk}",
        fields={"status": "active"},
    )

    large = [issue for issue in service.lint()["issues"] if issue["code"] == "note-large"]

    assert [issue["path"] for issue in large] == ["workstreams/active/renewal.md"]
    assert "summarize its oldest dated blocks" in large[0]["message"]


def test_lint_reports_every_problem_in_the_base(
    service: BrainService, owner: Agent, base_root: Path
):
    base_root.joinpath("knowledge/facts").mkdir(parents=True)
    base_root.joinpath("entities/tools").mkdir(parents=True)
    base_root.joinpath("entities/projects").mkdir(parents=True)
    base_root.joinpath("knowledge/facts/old-fact.md").write_text(
        "# No frontmatter\n", encoding="utf-8"
    )
    base_root.joinpath("entities/tools/broken.md").write_text(
        "---\ntype: tool\nauthor: atlas\n---\n# Broken\n\nSee [[nowhere]].\n", encoding="utf-8"
    )
    service.write_note(owner, "acme", "org", ACME)
    base_root.joinpath("entities/projects/acme.md").write_text(
        "---\nid: acme\ntype: project\nauthor: atlas\naliases: []\n---\n# Acme again\n",
        encoding="utf-8",
    )
    service.write_note(
        owner, "renewal", "workstream", "# Renewal\n\nNo state block.", fields={"status": "active"}
    )

    report = service.lint()

    by_path: dict[str, list[str]] = {}
    for issue in report["issues"]:
        by_path.setdefault(issue["path"], []).append(issue["code"])
    assert report["notes_checked"] == 5
    assert by_path["knowledge/facts/old-fact.md"] == [
        "format",
        "missing-author",
        "placement",
    ]
    assert by_path["entities/tools/broken.md"] == ["broken-link"]
    assert by_path["workstreams/active/renewal.md"] == ["missing-state"]
    assert by_path["entities/orgs/acme.md"] == ["duplicate-id"]
    assert by_path["entities/projects/acme.md"] == ["duplicate-id"]
    assert report["summary"] == {
        "format": 1,
        "missing-author": 1,
        "placement": 1,
        "broken-link": 1,
        "missing-state": 1,
        "duplicate-id": 2,
    }
    assert [issue["path"] for issue in report["issues"]] == sorted(
        issue["path"] for issue in report["issues"]
    )


def test_lint_reports_a_contradiction_that_is_still_open(service: BrainService, owner: Agent):
    service.write_note(
        owner, "price-a", "fact", "# Price A\n\nOne price.", fields={"verified": "2026-12-03"}
    )
    service.write_note(
        owner,
        "price-b",
        "fact",
        "# Price B\n\nAnother price.",
        fields={"verified": "2026-12-03", "contradicts": ["price-a"]},
    )

    report = service.lint()

    assert [(issue["path"], issue["code"]) for issue in report["issues"]] == [
        ("knowledge/facts/price-b.md", "contradiction-open")
    ]
    with pytest.raises(InvalidContentError) as exc:
        service.write_note(
            owner,
            "price-c",
            "fact",
            "# Price C\n\nA third price.",
            fields={"contradicts": ["no-such-note"]},
        )
    assert codes(exc) == ["broken-link"]


def test_times_follow_the_timezone_declared_in_the_index(
    settings, base_root: Path, collaborator: Agent
):
    from hippocampus_memory.composition import build_service

    base_root.joinpath("index.md").write_text("---\ntype: index\n---\n# Base\n", encoding="utf-8")
    service, index = build_service(settings)
    try:
        service.clock = FixedClock(dt.datetime(2026, 12, 3, 18, 5, tzinfo=UTC))
        service.write_note(collaborator, "acme", "org", ACME)

        assert service.timezone() is UTC
        assert service.append_entry(collaborator, "acme", "Note.")["entry"] == (
            "- 2026-12-03 18:05 Note. (support-bot)"
        )
    finally:
        index.close()


def test_a_note_can_declare_a_persona_and_be_found_by_it(service: BrainService, owner: Agent):
    service.write_note(
        owner, "pricing", "decision", "# Pricing\n\nFixed.", fields={"persona": "  marketing  "}
    )
    service.write_note(owner, "budget", "decision", "# Pricing of the budget\n\nYearly.")

    assert service.read_note("pricing")["frontmatter"]["persona"] == "marketing"
    assert [hit["id"] for hit in service.find_notes("pricing")["hits"]] == ["pricing", "budget"]
    found = service.find_notes("pricing", persona="marketing")
    assert ([hit["id"] for hit in found["hits"]], found["persona"]) == (["pricing"], "marketing")
    assert service.find_notes("pricing", persona="nobody")["hits"] == []

    # An empty persona means none: the field is left out, as in a note written before personas.
    service.write_note(owner, "pricing", "decision", "# Pricing\n\nFixed.", fields={"persona": " "})
    assert "persona" not in service.read_note("pricing")["frontmatter"]
    assert [hit["id"] for hit in service.find_notes("pricing")["hits"]] == ["pricing", "budget"]

    with pytest.raises(InvalidContentError) as exc:
        service.write_note(
            owner, "pricing", "decision", "# Pricing\n\nFixed.", fields={"persona": 42}
        )
    assert codes(exc) == ["invalid-field-value"]
    with pytest.raises(BadRequestError, match="invalid persona"):
        service.find_notes("pricing", persona="two\nlines")


def test_a_type_with_a_fixed_file_only_takes_its_own_id(
    service: BrainService, owner: Agent, base_root: Path
):
    # A note of type index with another id used to be written over index.md.
    service.write_note(owner, "index", "index", "# Base\n\nThe entry point.")
    index_before = (base_root / "index.md").read_text(encoding="utf-8")

    with pytest.raises(InvalidContentError) as exc:
        service.write_note(owner, "loose-notes", "index", "# Loose notes\n\nA list.")

    assert codes(exc) == ["fixed-file-id"]
    assert (base_root / "index.md").read_text(encoding="utf-8") == index_before


def test_each_project_keeps_its_own_handoff(service: BrainService, owner: Agent, base_root: Path):
    bakery = "/work/clients/bakery"
    florist = "/work/clients/florist/"

    written = service.set_handoff(owner, "## Goal\n\nBakery: deploy next.", scope=bakery)
    service.set_handoff(owner, "## Goal\n\nFlorist: new prices.", scope=florist)
    service.set_handoff(owner, "## Goal\n\nThe whole base.")

    assert written["path"].startswith("handoffs/") and written["scope"] == bakery
    # One project never erases another's handoff.
    bakery_context = service.get_context(scope=bakery)
    assert "Bakery: deploy next." in bakery_context["handoff"]
    assert "<!-- project: /work/clients/bakery -->" in bakery_context["handoff"]
    assert bakery_context["handoff_scope"] == bakery
    assert "The whole base." in bakery_context["handoff_without_project"]
    assert "Florist: new prices." in service.get_context(scope="/work/clients/florist")["handoff"]
    # A session without a project reads the handoff of the whole base, as before.
    assert "The whole base." in service.get_context()["handoff"]
    assert service.get_context(scope="/work/elsewhere")["handoff"] is None
    # Paths that read alike never share a file.
    from hippocampus_memory.rules.scope import handoff_path

    assert handoff_path("/a/AC.ME") != handoff_path("/a/AC-ME")
    assert (base_root / written["path"]).is_file()


def test_a_note_changed_since_it_was_read_is_not_replaced(service: BrainService, owner: Agent):
    first = service.write_note(owner, "acme", "org", ACME)
    read = service.read_note("acme")["version"]
    assert first["note"]["version"] == read

    # Another write lands between the read and the replacement.
    service.write_note(owner, "acme", "org", ACME + "\n- Moved offices.", expected_version=read)
    with pytest.raises(ConflictError) as exc:
        service.write_note(owner, "acme", "org", ACME + "\n- Stale edit.", expected_version=read)

    current = service.read_note("acme")
    assert current["version"] in str(exc.value)
    assert "Moved offices." in current["body"] and "Stale edit." not in current["body"]


def test_a_version_check_on_a_new_note_and_the_warning_without_one(
    service: BrainService, owner: Agent
):
    created = service.write_note(owner, "acme", "org", ACME, expected_version="")
    assert created["warnings"] == []
    with pytest.raises(ConflictError):
        service.write_note(owner, "acme", "org", ACME, expected_version="")

    replaced = service.write_note(owner, "acme", "org", ACME + "\n- Again.")
    assert [issue["code"] for issue in replaced["warnings"]] == ["unchecked-replace"]


def test_the_answer_names_who_wrote_the_entry_not_who_opened_the_day(
    service: BrainService, owner: Agent, collaborator: Agent
):
    service.append_entry(collaborator, "timeline", "Opened the day.")

    answer = service.append_entry(owner, "timeline", "Second line.")

    assert (answer["author"], answer["day_author"]) == ("guilherme", "support-bot")
