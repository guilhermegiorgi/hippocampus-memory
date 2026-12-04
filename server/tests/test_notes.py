"""Tests for the Markdown note format: frontmatter, title, aliases and links."""

from pathlib import Path

import pytest

from hippocampus_memory.domain.notes import (
    load_note,
    render_note,
    split_frontmatter,
    title_of,
)

VALID = """---
id: acme
type: org
aliases: [Acme, acme-client]
author: guilherme
url: https://acme.example
verified: 2026-11-12
---

# Acme

A client. See [[pricing]].
"""


def test_split_reads_frontmatter_and_body():
    frontmatter, body, problems = split_frontmatter(VALID)

    assert problems == []
    assert frontmatter == {
        "id": "acme",
        "type": "org",
        "aliases": ["Acme", "acme-client"],
        "author": "guilherme",
        "url": "https://acme.example",
        "verified": "2026-11-12",
    }
    assert body == "\n# Acme\n\nA client. See [[pricing]].\n"


def test_dates_are_kept_as_text():
    """YAML reads an unquoted date as a date object; notes use it as text."""
    frontmatter, _, _ = split_frontmatter(VALID)

    assert frontmatter["verified"] == "2026-11-12"


@pytest.mark.parametrize(
    "text, problem",
    [
        ("# No frontmatter\n", "missing frontmatter"),
        ("---\nid: acme\n", "unterminated frontmatter"),
        ("---\nid: [unclosed\n---\n", "frontmatter is not valid YAML"),
        ("---\n- one\n- two\n---\n", "frontmatter is not a mapping"),
    ],
)
def test_split_reports_format_problems_without_raising(text, problem):
    frontmatter, _, problems = split_frontmatter(text)

    assert frontmatter == {}
    assert problems == [problem]


def test_split_accepts_an_empty_block_and_dots_as_the_closing_fence():
    assert split_frontmatter("---\n---\n# Title\n") == ({}, "# Title\n", [])
    assert split_frontmatter("---\nid: acme\n...\n# Title\n") == (
        {"id": "acme"},
        "# Title\n",
        [],
    )


def test_render_writes_the_leading_fields_in_a_fixed_order_and_round_trips():
    text = render_note(
        "acme",
        "org",
        {
            "aliases": ["Acme", "acme-client"],
            "author": "guilherme",
            "url": "https://acme.example",
            "verified": "2026-11-12",
            "status": None,
        },
        "# Acme\n\nA client.\n",
    )

    assert text.splitlines()[:5] == [
        "---",
        "id: acme",
        "type: org",
        "aliases: [Acme, acme-client]",
        "author: guilherme",
    ]
    assert "status" not in text, "a field set to None is left out"
    frontmatter, body, problems = split_frontmatter(text)
    assert problems == []
    assert frontmatter["url"] == "https://acme.example"
    assert frontmatter["verified"] == "2026-11-12"
    assert body.strip() == "# Acme\n\nA client."


def test_render_keeps_the_type_of_each_value():
    text = render_note(
        "pricing",
        "decision",
        {"author": "atlas", "aliases": [], "supersedes": ["old-pricing"], "count": 3},
        "# Pricing\n",
    )
    frontmatter, _, problems = split_frontmatter(text)

    assert problems == []
    assert frontmatter["supersedes"] == ["old-pricing"]
    assert frontmatter["count"] == 3


def test_load_note_takes_the_id_from_the_file_name(tmp_path: Path):
    path = tmp_path / "acme.md"
    path.write_text(VALID, encoding="utf-8")

    note = load_note(path, "entities/orgs/acme.md")

    assert note.id == "acme"
    assert note.title == "Acme"
    assert note.author == "guilherme"
    assert note.aliases == ["Acme", "acme-client"]
    assert note.type == "org"
    assert note.links() == ["pricing"]
    assert note.problems == ()
    assert note.to_dict()["path"] == "entities/orgs/acme.md"


def test_load_note_reports_an_id_that_differs_from_the_file_name(tmp_path: Path):
    path = tmp_path / "acme.md"
    path.write_text(VALID.replace("id: acme", "id: other"), encoding="utf-8")

    note = load_note(path, "entities/orgs/acme.md")

    assert note.id == "acme"
    assert note.problems == ("frontmatter id 'other' differs from the file name",)


def test_a_single_alias_is_read_as_a_list(tmp_path: Path):
    path = tmp_path / "acme.md"
    path.write_text("---\naliases: Acme\n---\n# Acme\n", encoding="utf-8")

    assert load_note(path, "acme.md").aliases == ["Acme"]


def test_title_is_the_first_level_one_heading():
    assert title_of("Intro\n\n## Not this one\n\n# Real title ##\n") == "Real title"
    assert title_of("No heading here") is None


def test_the_persona_is_read_from_the_frontmatter(tmp_path: Path):
    path = tmp_path / "acme.md"
    path.write_text("---\npersona: marketing\n---\n# Acme\n", encoding="utf-8")

    assert load_note(path, "acme.md").persona == "marketing"

    # A note written before personas existed has none.
    path.write_text("---\nauthor: atlas\n---\n# Acme\n", encoding="utf-8")
    assert load_note(path, "acme.md").persona == ""
