"""Tests for the validation of the content an agent tries to write."""

from typing import Any

import pytest

from hippocampus_memory.domain.layout import Layout
from hippocampus_memory.rules.validation import link_issues, secret_issues, validate_note

BASE: dict[str, Any] = {
    "note_id": "acme",
    "note_type": "org",
    "body": "# Acme\n\nA client.",
    "aliases": [],
    "fields": {},
    "layout": Layout.default(),
    "known_ids": {"acme"},
    "max_bytes": 1000,
}


def codes(**changes: Any) -> list[str]:
    """Validate a note built from the defaults plus ``changes``; return its issue codes."""
    return sorted(issue.code for issue in validate_note(**{**BASE, **changes}))


def test_a_well_formed_note_has_no_issue():
    assert codes(fields={"url": "https://acme.example"}, aliases=["Acme Corp"]) == []


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"note_id": "Acme Corp"}, "invalid-id"),
        ({"note_type": "widget"}, "unknown-type"),
        ({"body": "A note without a heading"}, "missing-title"),
        ({"fields": {"author": "someone-else"}}, "reserved-field"),
        ({"fields": {"id": "other"}}, "reserved-field"),
        ({"fields": {"bad key!": "value"}}, "invalid-field"),
        ({"fields": {"repo": {"nested": "mapping"}}}, "invalid-field-value"),
        ({"aliases": [""]}, "invalid-alias"),
        ({"body": "# Title\n\n" + "x" * 1001}, "text-too-large"),
    ],
)
def test_each_broken_rule_is_reported(changes: dict[str, Any], code: str):
    assert codes(**changes) == [code]


def test_every_issue_is_reported_at_once():
    issues = validate_note(
        **{**BASE, "note_id": "Acme Corp", "note_type": "widget", "body": "No heading"}
    )

    assert sorted(issue.code for issue in issues) == ["invalid-id", "missing-title", "unknown-type"]


def test_the_fields_a_type_requires():
    assert "missing-field" in codes(note_type="workstream", fields={})
    assert "missing-field" not in codes(note_type="workstream", fields={"status": "active"})

    issues = validate_note(
        **{
            **BASE,
            "note_id": "ana--bot--pricing--2026-01-31",
            "note_type": "comms",
            "fields": {},
        }
    )
    assert [issue.message for issue in issues if issue.code == "missing-field"] == [
        "a note of type comms requires the field 'channel'",
        "a note of type comms requires the field 'date'",
    ]


def test_the_status_must_be_one_of_the_allowed_values():
    assert codes(note_type="workstream", fields={"status": "paused"}) == ["invalid-status"]
    assert codes(note_type="case", fields={"status": "resolved"}) == []


def test_timeline_ids_are_dates():
    assert codes(note_type="timeline-daily", note_id="yesterday") == ["invalid-id"]
    assert codes(note_type="timeline-daily", note_id="2026-01-31") == []
    assert codes(note_type="timeline-monthly", note_id="2026-13") == ["invalid-id"]
    assert codes(note_type="timeline-monthly", note_id="2026-01") == []


def test_a_conversation_date_is_a_date():
    fields = {"channel": "chat", "date": "31/01/2026"}

    assert codes(note_type="comms", note_id="call", fields=fields) == ["invalid-field-value"]


def test_links_must_point_to_existing_notes():
    assert codes(body="# Acme\n\nSee [[missing-note]].") == ["broken-link"]
    assert codes(body="# Acme\n\nLinks to itself: [[acme]].") == []


def test_fields_that_name_other_notes_must_point_to_existing_notes():
    fields = {"supersedes": ["old-pricing"], "contradicts": "other-fact"}

    issues = validate_note(**{**BASE, "note_type": "decision", "fields": fields})

    assert [issue.message for issue in issues] == [
        "the field supersedes points to no note: old-pricing",
        "the field contradicts points to no note: other-fact",
    ]
    settled = validate_note(
        **{
            **BASE,
            "note_type": "decision",
            "fields": fields,
            "known_ids": {"acme", "old-pricing", "other-fact"},
        }
    )
    assert settled == []


def test_credentials_are_refused_in_the_body_and_in_the_fields():
    assert codes(body="# Acme\n\npassword: abc12345") == ["secret"]
    assert codes(fields={"note": "token = abc12345"}) == ["secret"]
    assert codes(fields={"url": "https://acme.example"}) == []


def test_helpers_locate_an_issue_in_a_text():
    issues = secret_issues("fine\npassword: abc12345\n")

    assert [(issue.code, issue.line) for issue in issues] == [("secret", 2)]
    links = link_issues("[[]] and [[nowhere]]", known_ids=set())

    assert [(issue.code, issue.message) for issue in links] == [
        (
            "broken-link",
            "the link [[nowhere]] points to no note. Create that note first, or remove the link.",
        )
    ]


@pytest.mark.parametrize("persona", ["marketing", "Agente Comercial", "a" * 120])
def test_a_persona_is_free_text_on_one_line(persona: str):
    assert codes(fields={"persona": persona}) == []


@pytest.mark.parametrize("persona", ["", "   ", "two\nlines", "a" * 121, 42, ["marketing"], True])
def test_a_persona_that_is_not_a_short_single_line_text_is_refused(persona: Any):
    assert codes(fields={"persona": persona}) == ["invalid-field-value"]
