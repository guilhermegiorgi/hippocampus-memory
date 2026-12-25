"""Tests for the layout: where each type of note lives."""

import datetime as dt
from pathlib import Path

import pytest

from hippocampus_memory.bootstrap import create_base
from hippocampus_memory.composition import build_service
from hippocampus_memory.config import Settings
from hippocampus_memory.domain.errors import StorageError
from hippocampus_memory.domain.layout import DEFAULT_TYPE_SPECS, Layout, TypeSpec, is_valid_id
from hippocampus_memory.domain.notes import load_note
from hippocampus_memory.rules.auth import Agent


def note_at(tmp_path: Path, relative_path: str, frontmatter: str = "type: org") -> object:
    """Write a small note at ``relative_path`` and load it."""
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{frontmatter}\n---\n# Title\n", encoding="utf-8")
    return load_note(path, relative_path)


@pytest.mark.parametrize(
    "note_id, valid",
    [
        ("acme", True),
        ("catalogue-deploy", True),
        ("t12", True),
        ("2026-01-31", True),
        ("ana--atlas--pricing--2026-01-31", True),
        ("Acme", False),
        ("-acme", False),
        ("acme-", False),
        ("acme corp", False),
        ("", False),
        ("x" * 121, False),
    ],
)
def test_is_valid_id(note_id: str, valid: bool):
    assert is_valid_id(note_id) is valid


def test_the_path_follows_the_type():
    layout = Layout.default()

    assert layout.relative_path_for("acme", "org", {}) == "entities/orgs/acme.md"
    assert layout.relative_path_for("deploy", "procedure", {}) == ("knowledge/procedures/deploy.md")
    assert layout.relative_path_for("2026-01-31", "timeline-daily", {}) == (
        "timeline/daily/2026-01-31.md"
    )
    assert layout.relative_path_for("index", "index", {}) == "index.md"


def test_a_workstream_lives_in_the_folder_of_its_status():
    layout = Layout.default()

    assert layout.relative_path_for("renewal", "workstream", {"status": "active"}) == (
        "workstreams/active/renewal.md"
    )
    assert layout.relative_path_for("renewal", "workstream", {"status": "Someday"}) == (
        "workstreams/someday/renewal.md"
    )
    with pytest.raises(ValueError, match="status must be one of"):
        layout.relative_path_for("renewal", "workstream", {"status": "paused"})


def test_an_unknown_type_has_no_path():
    with pytest.raises(KeyError):
        Layout.default().relative_path_for("acme", "widget", {})


@pytest.mark.parametrize(
    "relative_path, frontmatter",
    [
        ("entities/people/ana.md", "type: person"),
        ("entities/orgs/acme.md", "type: org"),
        ("knowledge/preferences/atlas/autonomy.md", "type: preference"),
        ("workstreams/completed/renewal.md", "type: workstream"),
        ("workstreams/cases/ticket-7.md", "type: case"),
        ("index.md", "type: index"),
    ],
)
def test_a_note_in_the_folder_of_its_type_is_well_placed(
    tmp_path: Path, relative_path: str, frontmatter: str
):
    note = note_at(tmp_path, relative_path, frontmatter)

    assert Layout.default().placement_problem(note) is None


@pytest.mark.parametrize(
    "relative_path, frontmatter, expected",
    [
        ("entities/people/acme.md", "type: org", "belongs in entities/orgs"),
        ("entities/people/thing.md", "type: widget", "unknown type 'widget'"),
        ("workstreams/renewal.md", "type: workstream", "workstreams/active"),
        ("home.md", "type: index", "must be named index.md"),
        ("knowledge/facts/x.md", "type: person", "belongs in entities/people"),
    ],
)
def test_a_note_outside_its_place_is_reported(
    tmp_path: Path, relative_path: str, frontmatter: str, expected: str
):
    note = note_at(tmp_path, relative_path, frontmatter)

    assert expected in Layout.default().placement_problem(note)


def test_a_base_can_register_its_own_types():
    layout = Layout.default()
    layout.register(TypeSpec("place", ("entities/places",)))

    assert "place" in layout
    assert layout.relative_path_for("north-farm", "place", {}) == "entities/places/north-farm.md"
    assert "entities/places" in layout.scan_folders


def test_the_folders_of_a_new_base_match_the_guide():
    folders = set(Layout.default().starter_folders)

    assert folders == {
        "entities/people",
        "entities/orgs",
        "entities/projects",
        "entities/tools",
        "knowledge/facts",
        "knowledge/decisions",
        "knowledge/procedures",
        "knowledge/preferences",
        "workstreams/active",
        "workstreams/completed",
        "workstreams/someday",
        "workstreams/tasks",
        "timeline/daily",
        "comms/chat",
    }


# -- Types the base declares ------------------------------------------------------


def test_a_base_declares_types_of_its_own(tmp_path: Path):
    (tmp_path / "types.yml").write_text(
        "- type: client\n"
        "  folder: entities/clients\n"
        "  max_bytes: 2048\n"
        "- type: meeting\n"
        "  folder: timeline/meetings\n"
        "  required: [date]\n"
        "  references: [project]\n",
        encoding="utf-8",
    )

    layout = Layout.load(tmp_path)

    assert layout.relative_path_for("acme", "client", {}) == "entities/clients/acme.md"
    assert layout.get("meeting").required == ("date",)
    assert layout.get("meeting").references == ("project",)
    assert "entities/clients" in layout.scan_folders
    assert "org" in layout.types, "the types of the guide stay"


def test_a_type_of_the_guide_can_be_moved_by_the_base(tmp_path: Path):
    (tmp_path / "types.yml").write_text(
        "- type: org\n  folder: entities/clients\n", encoding="utf-8"
    )

    layout = Layout.load(tmp_path)

    assert layout.relative_path_for("acme", "org", {}) == "entities/clients/acme.md"


def test_an_invalid_types_file_is_reported_and_never_guesses(tmp_path: Path):
    types = tmp_path / "types.yml"
    types.write_text("- type: client\n  color: blue\n", encoding="utf-8")
    with pytest.raises(StorageError, match="unknown fields color"):
        Layout.load(tmp_path)
    types.write_text("type: client\n", encoding="utf-8")
    with pytest.raises(StorageError, match="must hold a list"):
        Layout.load(tmp_path)
    types.write_text("", encoding="utf-8")
    assert [spec.type for spec in Layout.load(tmp_path)._specs.values()] == [
        spec.type for spec in DEFAULT_TYPE_SPECS
    ]


def test_a_new_base_gets_the_types_file_as_a_commented_example(tmp_path: Path):
    root = tmp_path / "brain"

    create_base(root, today=dt.date(2026, 12, 3))

    text = (root / "types.yml").read_text(encoding="utf-8")
    assert "# - type: client" in text
    assert Layout.load(root).get("client") is None, "the example declares nothing yet"


def test_a_note_of_a_custom_type_is_written_in_its_folder_and_checked(
    settings: Settings, base_root: Path, owner: Agent
):
    (base_root / "types.yml").write_text(
        "- type: client\n  folder: entities/clients\n", encoding="utf-8"
    )
    service, index = build_service(settings)
    try:
        written = service.write_note(owner, "acme", "client", "# Acme\n\nA client.")

        assert written["note"]["path"] == "entities/clients/acme.md"
        assert [hit["id"] for hit in service.find_notes("client", "client")["hits"]] == ["acme"]
        assert service.lint()["issues"] == []
    finally:
        index.close()


def test_research_is_a_type_whose_folder_appears_only_with_the_first_note(tmp_path: Path):
    """A deep study is its own kind of knowledge, and not every base does research."""
    layout = Layout.default()

    assert "knowledge/research" in layout.scan_folders
    # Like cases and monthly summaries, the folder is not created for every base.
    assert "knowledge/research" not in layout.starter_folders
    assert layout.relative_path_for("soja-2027", "research", {}) == (
        "knowledge/research/soja-2027.md"
    )
    assert "research" in layout.types


def test_the_reference_size_of_research_is_the_one_the_guide_promises():
    """The format asks for sources one per line, so the note is long by design.

    The guide's table and this number are read together, and nothing else
    checks that they agree: a note of the size the guide allows must not be
    reported by the linter.
    """
    research = Layout.default().get("research")

    assert research is not None
    assert research.max_bytes == 16384


def test_a_note_that_grows_with_its_history_has_a_far_higher_reference_size():
    """A workstream, a task or a running-record decision grows by design.

    Section 9 of the guide says so in as many words. A reference size that
    treats them like a note about a single subject turns the warning into
    noise, and a warning that fires on a quarter of a base is not read.
    """
    layout = Layout.default()

    for note_type in (
        "workstream",
        "task",
        "case",
        "decision",
        "timeline-daily",
        "timeline-monthly",
        "comms",
        "index",
    ):
        spec = layout.get(note_type)
        assert spec is not None, note_type
        assert spec.max_bytes == 32768, note_type

    # The note about one subject stays tight: there, size means two subjects
    # ended up in the same note.
    for note_type in ("person", "org", "project", "tool", "fact"):
        spec = layout.get(note_type)
        assert spec is not None, note_type
        assert spec.max_bytes == 2048, note_type
