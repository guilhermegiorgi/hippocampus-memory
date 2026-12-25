"""Tests for the passage that answers a search, and for comparing words by form.

A hit used to carry the note and a snippet of a few words, and the agent read
the whole note to find what answered. Now it carries the passage: the block
of the note where the words are, the section it sits under, and the other
sections that mention them, so the note is read only when that is not enough.
"""

from __future__ import annotations

import pytest

from hippocampus_memory.domain.words import fold, stem
from hippocampus_memory.rules.passages import PASSAGE_CHARACTERS, best_passage, split_blocks
from test_documents import CountingEmbedder

TASK = """# Move the catalogue

What it is and why.

## History

- 2026-12-01 Opened.
- 2026-12-03 The owner decided to keep Postgres for the catalogue.
  - Detail under the entry.
- 2026-12-04 Something else.

## Notes

Postgres is used by the reports too.
"""


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("decisão", "decisões"),
        ("decisão", "decisao"),
        ("configuração", "configurações"),
        ("tarefa", "tarefas"),
        ("deploy", "deployed"),
        ("note", "notes"),
    ],
)
def test_the_forms_of_one_word_meet(one: str, other: str):
    assert stem(one) == stem(other)


def test_a_short_word_is_never_cut_into_another():
    """A stem below four letters would make different words meet."""
    assert stem("ação") == "acao"
    assert stem("nave") == "nave"
    assert fold("Decisão") == "decisao"


def test_a_dated_entry_is_one_block_with_what_is_indented_under_it():
    blocks = split_blocks(TASK)

    entry = next(block for block in blocks if "decided" in block.text)

    assert entry.section == "Move the catalogue > History"
    assert entry.text.endswith("Detail under the entry.")
    assert "Something else" not in entry.text


def test_the_passage_is_the_block_with_the_words_and_names_the_other_sections():
    passage = best_passage(TASK, "decided Postgres")

    assert passage is not None
    assert passage["matched"] == "words"
    assert passage["text"].startswith("- 2026-12-03 The owner decided")
    assert passage["section"] == "Move the catalogue > History"
    assert passage["other_sections"] == ["Move the catalogue > Notes"]


def test_without_any_word_of_the_query_the_definition_is_the_passage():
    passage = best_passage(TASK, "zebra")

    assert passage == {
        "section": "Move the catalogue",
        "text": "What it is and why.",
        "matched": "start",
        "other_sections": [],
    }


def test_a_note_found_by_meaning_points_at_the_part_that_matched():
    passage = best_passage(TASK, "zebra", chunk="Postgres is used by the reports too.")

    assert passage is not None
    assert passage["matched"] == "meaning"
    assert passage["section"] == "Move the catalogue > Notes"


def test_a_long_block_is_cut_around_the_first_word():
    body = "# Long\n\n" + "filler " * 200 + "the harvest starts here " + "tail " * 200

    passage = best_passage(body, "harvest")

    assert passage is not None
    assert len(passage["text"]) <= PASSAGE_CHARACTERS + 2
    assert "harvest" in passage["text"]
    assert passage["text"].startswith("…") and passage["text"].endswith("…")


def test_find_notes_returns_the_passage_and_finds_the_other_forms(service, owner):
    service.write_note(
        owner,
        "catalogue-move",
        "decision",
        "# Catálogo\n\nO que é.\n\n## Histórico\n\n- 2026-12-03 Decisões tomadas sobre o banco.\n",
    )

    answer = service.find_notes("decisão", meaning=False)

    hit = next(hit for hit in answer["hits"] if hit["id"] == "catalogue-move")
    assert hit["passage"]["text"] == "- 2026-12-03 Decisões tomadas sobre o banco."
    assert hit["passage"]["section"] == "Histórico"


def test_every_mode_of_the_search_returns_passages(service, owner):
    service.embedder = CountingEmbedder()
    service.write_note(
        owner,
        "field-work",
        "fact",
        "# Field work\n\nIntro.\n\n## Season\n\n"
        "The harvest depends on the soil and on the tractor.",
    )
    service.refresh_note_vectors()

    for meaning in (None, True):
        answer = service.find_notes("harvest tractor", meaning=meaning)
        hit = next(hit for hit in answer["hits"] if hit["id"] == "field-work")
        assert hit["passage"]["section"] == "Season", answer["mode"]
        assert "_chunk" not in hit
