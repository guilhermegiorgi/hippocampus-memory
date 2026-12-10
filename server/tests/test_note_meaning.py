"""Tests for finding notes by meaning.

The vectors of the notes are derived from the base: they are brought up to
date by comparing a digest of each note, never during a write, and the search
falls back to the words whenever it cannot search by meaning.

No test reaches the network. The embedder is the word-counting fake of the
document tests, so a question about the harvest finds the note about soil and
tractors even when it shares no word with the query but those of the fake's
vocabulary.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from hippocampus_memory.domain.errors import EmbeddingError
from hippocampus_memory.service.meaning import NoteVectorWorker
from test_documents import CountingEmbedder

FIELD = "# Field work\n\nThe harvest depends on the soil and on the tractor."
DEAL = "# Supplier deal\n\nThe contract is renewed every year at the same price."


@pytest.fixture
def meaning(service):
    """A service that can embed, with a fake that never reaches the network."""
    service.embedder = CountingEmbedder()
    return service


def ids(answer: dict) -> list[str]:
    return [hit["id"] for hit in answer["hits"]]


def test_a_note_is_found_by_meaning_after_a_refresh(meaning, owner):
    # The test base starts with notes of its own; embed them first.
    already = meaning.refresh_note_vectors()["notes"]
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)

    outcome = meaning.refresh_note_vectors()
    answer = meaning.find_notes("when do we renew with the supplier", meaning=True)

    assert outcome["embedded"] == 2
    assert answer["mode"] == "meaning"
    assert ids(answer)[0] == "supplier-deal"
    assert "contract" in answer["hits"][0]["snippet"]
    assert answer["notes_embedded"] == already + 2


def test_a_write_never_reaches_the_embedding_service(meaning, owner, collaborator):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.append_entry(collaborator, "field-work", "Checked the tractor.")

    assert meaning.embedder.calls == []


def test_only_the_notes_that_changed_are_embedded_again(meaning, owner, collaborator):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)
    meaning.refresh_note_vectors()
    meaning.embedder.calls.clear()
    stored = meaning.note_vectors.count()

    assert meaning.refresh_note_vectors()["embedded"] == 0
    assert meaning.embedder.calls == []

    meaning.append_entry(collaborator, "field-work", "The price of the tractor went up.")
    outcome = meaning.refresh_note_vectors()

    assert outcome["embedded"] == 1
    assert all("Field work" in text for text in meaning.embedder.calls[0])
    # The note keeps only the chunks of its new text.
    assert meaning.note_vectors.count() == stored


def test_a_deleted_note_leaves_the_vectors(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)
    meaning.refresh_note_vectors()

    meaning.delete_note(owner, "field-work", "test")
    outcome = meaning.refresh_note_vectors()

    assert outcome["removed"] == 1
    assert "field-work" not in ids(meaning.find_notes("harvest soil", meaning=True))


def test_the_vectors_can_be_deleted_and_rebuilt(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)
    meaning.refresh_note_vectors()
    before = meaning.find_notes("harvest", meaning=True)["hits"]

    meaning.note_vectors.forget(list(meaning.note_vectors.digests()))
    meaning.refresh_note_vectors()

    assert meaning.find_notes("harvest", meaning=True)["hits"] == before


def test_a_new_model_embeds_every_note_again(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.refresh_note_vectors()
    meaning.embedder = CountingEmbedder(model="counter-2")
    outcome = meaning.refresh_note_vectors()

    assert outcome["embedded"] == outcome["notes"]
    assert meaning.refresh_note_vectors()["embedded"] == 0


def test_a_note_holding_a_credential_is_never_sent(meaning, owner, base_root: Path):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    # Written by hand, so it never passed the rules of a write.
    leaked = base_root / "knowledge" / "facts" / "leaked.md"
    leaked.parent.mkdir(parents=True, exist_ok=True)
    leaked.write_text(
        "---\nid: leaked\ntype: fact\naliases: []\nauthor: guilherme\n---\n"
        "# Leaked\n\nThe harvest key: AKIAIOSFODNN7EXAMPLE\n",
        encoding="utf-8",
    )

    outcome = meaning.refresh_note_vectors()

    assert outcome["skipped"] == 1
    sent = " ".join(text for call in meaning.embedder.calls for text in call)
    assert "AKIA" not in sent
    assert "leaked" not in ids(meaning.find_notes("harvest", meaning=True))


def test_the_type_and_the_persona_narrow_the_search(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD, fields={"persona": "agro"})
    meaning.write_note(
        owner, "field-plan", "decision", "# Field plan\n\nBuy a tractor before the harvest."
    )
    meaning.refresh_note_vectors()

    assert ids(meaning.find_notes("harvest tractor", "decision", meaning=True)) == ["field-plan"]
    assert ids(meaning.find_notes("harvest tractor", persona="agro", meaning=True)) == [
        "field-work"
    ]


def test_without_an_embedding_service_the_words_are_searched(service, owner):
    service.write_note(owner, "field-work", "fact", FIELD)

    answer = service.find_notes("harvest", meaning=True)

    assert service.refresh_note_vectors() == {"enabled": False}
    assert answer["mode"] == "words"
    assert "no embedding service" in answer["fallback"]
    assert ids(answer) == ["field-work"]


def test_a_failing_embedding_service_falls_back_to_the_words(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)

    def refuse(text: str) -> np.ndarray:
        raise EmbeddingError("the provider refused the request")

    meaning.embedder.embed_query = refuse
    answer = meaning.find_notes("harvest", meaning=True)

    assert answer["mode"] == "words"
    assert "refused" in answer["fallback"]
    assert ids(answer) == ["field-work"]


def test_by_default_words_and_meaning_are_searched_together(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)
    # Shares the word "yearly" with the query but nothing of its meaning.
    meaning.write_note(owner, "yearly-review", "fact", "# Yearly review\n\nA yearly meeting.")
    meaning.refresh_note_vectors()

    answer = meaning.find_notes("yearly renew of the contract")

    assert answer["mode"] == "hybrid"
    found = ids(answer)
    # Found by its words only, and by its meaning only: both come back.
    assert "yearly-review" in found and "supplier-deal" in found
    assert found[0] == "supplier-deal"


def test_a_note_named_by_the_query_stays_first(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)
    meaning.refresh_note_vectors()

    assert ids(meaning.find_notes("field-work"))[0] == "field-work"


def test_words_only_never_reaches_the_embedding_service(meaning, owner):
    meaning.write_note(owner, "field-work", "fact", FIELD)

    answer = meaning.find_notes("harvest", meaning=False)

    assert "mode" not in answer
    assert meaning.embedder.calls == []


def test_the_worker_follows_the_commits(meaning, owner):
    worker = NoteVectorWorker(meaning, delay=0.01, period=60)
    meaning.on_commit(worker.request)
    worker.start()
    try:
        meaning.write_note(owner, "field-work", "fact", FIELD)
        deadline = time.monotonic() + 5
        while meaning.note_vectors.count()[0] < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        worker.stop()

    assert meaning.note_vectors.count()[0] >= 1


def test_a_free_question_is_not_drowned_by_common_words(meaning, owner):
    meaning.write_note(owner, "supplier-deal", "decision", DEAL)
    # Holds the common words of the question, nothing of its meaning.
    meaning.write_note(owner, "diary", "fact", "# Diary\n\nWhen we went to the market of the town.")
    meaning.refresh_note_vectors()

    answer = meaning.find_notes("when do we renew the contract of the supplier")

    assert answer["mode"] == "hybrid"
    assert ids(answer)[0] == "supplier-deal"
    # No note holds every word, so the words add nothing: the diary is scored
    # by its meaning alone, never boosted by "the" and "of".
    diary = next(hit for hit in answer["hits"] if hit["id"] == "diary")
    assert diary["score"] <= 1 / 61 + 1e-9
