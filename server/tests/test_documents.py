"""Tests for searching documents by meaning.

A document is not a note and must never become one, so these tests check both
what the search does and what it leaves alone: after a document is ingested,
the base holds exactly the notes it held before.

No test reaches the network. The embedder is a fake that counts words, which
makes closeness predictable: a question about contracts finds the paragraph
about contracts.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from collections.abc import Sequence
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastmcp import Client

from conftest import NOW, OWNER_TOKEN, running_lifespan
from hippocampus_memory.api.app import create_app
from hippocampus_memory.api.identity import RequestIdentity, acting_as
from hippocampus_memory.api.mcp import build_mcp
from hippocampus_memory.domain.errors import (
    BadRequestError,
    EmbeddingError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.service.documents import cut_into_chunks
from hippocampus_memory.storage.embeddings import KEY_SETTING, OPENAI, HttpEmbedder, unit

#: The words the fake embedder has an axis for.
VOCABULARY = ("contract", "renew", "price", "harvest", "soil", "tractor")


class CountingEmbedder:
    """An embedder that turns a text into the words it holds.

    Two texts are close when they use the same words, which is enough to tell
    whether the right passage came back. ``calls`` keeps every list of texts it
    was given, so a test can check what was, and was not, sent away.
    """

    def __init__(self, provider: str = "fake", model: str = "counter-1") -> None:
        self.provider = provider
        self.model = model
        self.calls: list[list[str]] = []
        #: Called while embedding, which is how a test checks the lock.
        self.during: object = None

    def _vector(self, text: str) -> np.ndarray:
        counts = [float(text.lower().count(word)) for word in VOCABULARY]
        if not any(counts):
            counts[0] = 0.001
        return unit(counts)

    def embed_documents(self, texts: Sequence[str]) -> list[np.ndarray]:
        self.calls.append(list(texts))
        if callable(self.during):
            self.during()
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> np.ndarray:
        self.calls.append([text])
        return self._vector(text)


CONTRACTS = "The contract is renewed every year."
HARVEST = "The harvest depends on the soil and on the tractor."


@pytest.fixture
def documents(service):
    """A service that can embed, with a fake that never reaches the network."""
    service.embedder = CountingEmbedder()
    return service


def bound(service, **limits: int) -> None:
    """Tighten a limit of the service, which is otherwise fixed."""
    service.limits = dataclasses.replace(service.limits, **limits)


# -- Ingesting ---------------------------------------------------------------


def test_a_document_is_cut_into_chunks_and_stored(documents, collaborator):
    bound(documents, chunk_characters=60)

    answer = documents.ingest_document(
        collaborator,
        "manual-2026",
        text=f"{CONTRACTS}\n\n{HARVEST}",
        title="Manual",
        source="/shelf/manual.pdf",
    )

    stored = answer["document"]
    assert stored["document"] == "manual-2026"
    assert stored["chunks"] == 2
    assert stored["agent"] == collaborator.id
    assert (stored["provider"], stored["model"]) == ("fake", "counter-1")
    assert stored["source"] == "/shelf/manual.pdf"
    assert documents.list_documents(collaborator)["chunks"] == 2


def test_chunks_given_by_the_caller_are_kept_as_they_are(documents, collaborator):
    documents.ingest_document(collaborator, "cut-already", chunks=[CONTRACTS, HARVEST])

    assert documents.embedder.calls == [[CONTRACTS, HARVEST]]


def test_a_document_never_becomes_a_note(documents, collaborator):
    before = documents.stats()["notes"]
    files_before = sorted(path.name for path in documents.base.root.rglob("*.md"))

    documents.ingest_document(collaborator, "manual-2026", text=f"{CONTRACTS}\n\n{HARVEST}")

    assert documents.stats()["notes"] == before
    assert sorted(path.name for path in documents.base.root.rglob("*.md")) == files_before
    assert documents.find_notes("harvest")["hits"] == []


def test_ingesting_the_same_id_again_replaces_what_it_held(documents, collaborator):
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS, HARVEST])

    answer = documents.ingest_document(collaborator, "manual-2026", chunks=["Only this one."])

    assert answer["document"]["chunks"] == 1
    listing = documents.list_documents(collaborator)
    assert (listing["total"], listing["chunks"]) == (1, 1)


def test_a_document_may_point_at_a_note_that_exists(documents, collaborator):
    documents.write_note(collaborator, "soil-report", "fact", "# Soil report\n\nWhat we know.\n")

    answer = documents.ingest_document(
        collaborator, "report.pdf", chunks=[HARVEST], note="soil-report"
    )

    assert answer["document"]["note"] == "soil-report"


def test_a_document_that_points_at_no_note_is_refused(documents, collaborator):
    with pytest.raises(NotFoundError, match="no note has the id"):
        documents.ingest_document(collaborator, "report.pdf", chunks=[HARVEST], note="absent")


def test_an_empty_or_malformed_document_is_refused(documents, collaborator):
    with pytest.raises(BadRequestError, match="the document is empty"):
        documents.ingest_document(collaborator, "empty", text="   ")
    with pytest.raises(BadRequestError, match="invalid document id"):
        documents.ingest_document(collaborator, "Not An Id", chunks=[CONTRACTS])
    with pytest.raises(BadRequestError, match="not both and not neither"):
        documents.ingest_document(collaborator, "manual", text=CONTRACTS, chunks=[CONTRACTS])
    with pytest.raises(BadRequestError, match="not both and not neither"):
        documents.ingest_document(collaborator, "manual")


def test_a_document_too_large_is_refused_before_it_is_sent(documents, collaborator):
    bound(documents, max_document_bytes=50)

    with pytest.raises(BadRequestError, match="the limit is 50"):
        documents.ingest_document(collaborator, "long", text=f"{CONTRACTS}\n\n{HARVEST}")

    assert documents.embedder.calls == []


def test_too_many_chunks_are_refused(documents, collaborator):
    bound(documents, max_document_chunks=1)

    with pytest.raises(BadRequestError, match="the limit is 1"):
        documents.ingest_document(collaborator, "long", chunks=[CONTRACTS, HARVEST])


def test_a_document_that_holds_a_credential_is_never_sent_away(documents, collaborator):
    secret = "a document carrying\napi_key: abcd1234efgh5678ijkl\nby mistake"

    with pytest.raises(InvalidContentError) as refused:
        documents.ingest_document(collaborator, "leaky", text=secret)

    assert "take the credential out first" in refused.value.message
    assert refused.value.details
    # The point of refusing: nothing reached the embedding service.
    assert documents.embedder.calls == []


# -- Searching ---------------------------------------------------------------


def test_the_passage_that_answers_the_question_comes_first(documents, collaborator):
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS, HARVEST])

    answer = documents.search_documents(collaborator, "when do we renew the contract?")

    assert answer["count"] == 2
    assert answer["hits"][0]["text"] == CONTRACTS
    assert answer["hits"][0]["score"] > answer["hits"][1]["score"]
    assert answer["hits"][0]["document"] == "manual-2026"
    assert answer["hits"][0]["position"] == 0
    assert (answer["provider"], answer["model"]) == ("fake", "counter-1")


def test_a_search_may_stay_inside_one_document(documents, collaborator):
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS])
    documents.ingest_document(collaborator, "notes.txt", chunks=[HARVEST])

    answer = documents.search_documents(collaborator, "harvest", document="manual-2026")

    assert [hit["document"] for hit in answer["hits"]] == ["manual-2026"]


def test_chunks_of_another_model_are_never_compared(documents, collaborator):
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS, HARVEST])

    # The deployment changed its model: the old vectors say nothing about the new ones.
    documents.embedder = CountingEmbedder(model="counter-2")
    answer = documents.search_documents(collaborator, "contract")

    assert answer["hits"] == []
    assert answer["model"] == "counter-2"


def test_an_empty_query_and_a_silly_limit_are_refused(documents, collaborator):
    with pytest.raises(BadRequestError, match="the query is empty"):
        documents.search_documents(collaborator, "  ")
    with pytest.raises(BadRequestError, match="at least 1"):
        documents.search_documents(collaborator, "contract", limit=0)


def test_a_search_returns_no_more_than_the_service_allows(documents, collaborator):
    bound(documents, max_document_hits=1)
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS, HARVEST])

    assert documents.search_documents(collaborator, "contract", limit=50)["count"] == 1


# -- Without an embedding service --------------------------------------------


def test_without_a_key_the_rest_of_the_service_still_works(service, collaborator):
    assert service.embedder is None

    with pytest.raises(EmbeddingError) as refused:
        service.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS])
    with pytest.raises(EmbeddingError):
        service.search_documents(collaborator, "contract")

    assert KEY_SETTING in refused.value.message
    assert refused.value.code == "embedding_error"
    # Notes are untouched by the absence of an embedding service.
    assert service.get_context()["stats"]["notes"] == 1


# -- Deleting ----------------------------------------------------------------


def test_the_agent_that_ingested_a_document_may_delete_it(documents, collaborator):
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS])

    answer = documents.forget_document(collaborator, "manual-2026")

    assert (answer["forgotten"], answer["chunks"]) == (True, 1)
    assert documents.list_documents(collaborator)["total"] == 0


def test_a_collaborator_does_not_delete_what_another_ingested(documents, collaborator, owner):
    documents.ingest_document(owner, "manual-2026", chunks=[CONTRACTS])

    with pytest.raises(PermissionDeniedError, match="deletes only what it ingested"):
        documents.forget_document(collaborator, "manual-2026")

    # The owner and the curator may.
    assert documents.forget_document(owner, "manual-2026")["forgotten"] is True


def test_deleting_a_document_that_was_never_ingested_is_reported(documents, collaborator):
    with pytest.raises(NotFoundError, match="no document"):
        documents.forget_document(collaborator, "absent")


# -- The lock ----------------------------------------------------------------


def test_the_base_is_not_locked_while_a_document_is_embedded(documents, collaborator):
    """Embedding reaches the network. No agent should wait on a note for it."""
    reached: list[bool] = []

    def try_to_take_the_lock() -> None:
        def attempt() -> None:
            taken = documents.lock.acquire(timeout=0.5)
            reached.append(taken)
            if taken:
                documents.lock.release()

        # Another thread, because the lock lets the same thread in twice.
        worker = threading.Thread(target=attempt)
        worker.start()
        worker.join()

    documents.embedder.during = try_to_take_the_lock
    documents.ingest_document(collaborator, "manual-2026", chunks=[CONTRACTS])

    assert reached == [True]


# -- Cutting -----------------------------------------------------------------


def test_text_is_cut_at_the_paragraphs():
    text = "First paragraph.\n\nSecond paragraph.\n\n\nThird one."

    assert cut_into_chunks(text, 40) == ["First paragraph.\n\nSecond paragraph.", "Third one."]


def test_paragraphs_are_packed_together_while_they_fit():
    assert cut_into_chunks("One.\n\nTwo.\n\nThree.", 200) == ["One.\n\nTwo.\n\nThree."]


def test_a_paragraph_longer_than_a_chunk_is_cut_between_sentences():
    text = "A first sentence here. A second sentence here. A third sentence here."

    chunks = cut_into_chunks(text, 46)

    assert chunks == ["A first sentence here. A second sentence here.", "A third sentence here."]
    assert all(len(chunk) <= 46 for chunk in chunks)


def test_a_sentence_longer_than_a_chunk_is_cut_where_it_must_be():
    chunks = cut_into_chunks("x" * 25, 10)

    assert chunks == ["x" * 10, "x" * 10, "x" * 5]


def test_nothing_comes_of_nothing():
    assert cut_into_chunks("   \n\n  ", 100) == []


# -- Through the adapters ----------------------------------------------------


@pytest.fixture
async def http(settings):
    """An HTTP client on a service that can embed."""
    app = create_app(settings)
    app.state.service.clock = FixedClock(NOW)
    app.state.service.embedder = CountingEmbedder()
    async with running_lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as opened:
            opened.headers["Authorization"] = f"Bearer {OWNER_TOKEN}"
            yield opened


@pytest.mark.anyio
async def test_a_document_is_ingested_searched_and_deleted_over_rest(http):
    ingested = await http.put(
        "/v1/documents/manual-2026",
        json={"chunks": [CONTRACTS, HARVEST], "title": "Manual", "source": "/shelf/manual.pdf"},
    )
    assert ingested.status_code == 200
    assert ingested.json()["document"]["chunks"] == 2

    found = await http.get("/v1/documents/search", params={"q": "renew the contract"})
    assert found.status_code == 200
    assert found.json()["hits"][0]["text"] == CONTRACTS

    listed = await http.get("/v1/documents")
    assert [item["document"] for item in listed.json()["documents"]] == ["manual-2026"]

    deleted = await http.delete("/v1/documents/manual-2026")
    assert deleted.json() == {"document": "manual-2026", "forgotten": True, "chunks": 2}
    assert (await http.get("/v1/documents")).json()["total"] == 0


@pytest.mark.anyio
async def test_without_an_embedding_service_rest_says_which_setting_is_missing(client):
    answer = await client.put("/v1/documents/manual-2026", json={"chunks": [CONTRACTS]})

    assert answer.status_code == 503
    error = answer.json()["error"]
    assert error["code"] == "embedding_error"
    assert KEY_SETTING in error["message"]


@pytest.mark.anyio
async def test_a_document_is_ingested_and_searched_over_mcp(documents, collaborator):
    with acting_as(collaborator):
        async with Client(build_mcp(documents, RequestIdentity(None))) as mcp:
            await mcp.call_tool(
                "ingest_document", {"document": "manual-2026", "chunks": [CONTRACTS, HARVEST]}
            )
            found = await mcp.call_tool("search_documents", {"query": "renew the contract"})
            listed = await mcp.call_tool("list_documents", {})

    assert json.loads(found.content[0].text)["hits"][0]["text"] == CONTRACTS
    assert json.loads(listed.content[0].text)["chunks"] == 2


# -- Choosing a provider -----------------------------------------------------


def test_no_key_means_no_embedder_and_a_service_that_still_runs():
    from hippocampus_memory.composition import build_embedder
    from hippocampus_memory.config import Settings

    assert build_embedder(Settings(base_path=Path("."))) is None


def test_the_provider_and_the_model_come_from_the_configuration():
    from hippocampus_memory.composition import build_embedder
    from hippocampus_memory.config import Settings

    voyage = build_embedder(Settings(base_path=Path("."), embedding_api_key="a-key-for-a-test"))
    openai = build_embedder(
        Settings(
            base_path=Path("."),
            embedding_api_key="a-key-for-a-test",
            embedding_provider="openai",
            embedding_model="text-embedding-3-large",
            embedding_url="http://127.0.0.1:8080/v1/embeddings",
        )
    )

    assert (voyage.provider, voyage.model) == ("voyage", "voyage-4-large")
    assert voyage.url == "https://api.voyageai.com/v1/embeddings"
    assert (openai.provider, openai.model) == ("openai", "text-embedding-3-large")
    assert openai.url == "http://127.0.0.1:8080/v1/embeddings"
    voyage.close()
    openai.close()


def test_a_provider_nobody_knows_says_which_ones_exist():
    from hippocampus_memory.composition import build_embedder
    from hippocampus_memory.config import Settings

    with pytest.raises(EmbeddingError, match="unknown embedding provider"):
        build_embedder(
            Settings(base_path=Path("."), embedding_api_key="a-key", embedding_provider="acme")
        )


def test_a_chunk_the_caller_cut_too_large_is_refused(documents, collaborator):
    bound(documents, max_chunk_characters=20)

    with pytest.raises(BadRequestError, match="the limit is 20"):
        documents.ingest_document(collaborator, "long", chunks=["x" * 21])

    assert documents.embedder.calls == []


def test_the_openai_profile_sends_the_shape_that_service_expects():
    """The second profile has no place for what a text is for, and may be redirected."""
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        bodies[-1]["__url__"] = str(request.url)
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [3.0, 4.0]}]},
        )

    embedder = HttpEmbedder(
        OPENAI,
        "a-key-invented-for-the-tests",
        url="http://127.0.0.1:8080/v1/embeddings",
        transport=httpx.MockTransport(handler),
    )
    with embedder:
        vector = embedder.embed_query("How is a contract renewed?")

    assert bodies[0]["model"] == "text-embedding-3-small"
    assert bodies[0]["encoding_format"] == "float"
    # OpenAI's shape has no input_type: asking for one would be refused.
    assert "input_type" not in bodies[0]
    assert bodies[0]["__url__"] == "http://127.0.0.1:8080/v1/embeddings"
    assert list(vector) == [0.6, 0.8]


def test_a_local_server_that_asks_for_no_credential_is_reachable():
    """An address on its own is enough, and no header is sent when there is no key."""
    from hippocampus_memory.composition import build_embedder
    from hippocampus_memory.config import Settings

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]})

    built = build_embedder(
        Settings(base_path=Path("."), embedding_url="http://127.0.0.1:8080/v1/embeddings")
    )
    assert built is not None
    built.close()

    embedder = HttpEmbedder(OPENAI, "", transport=httpx.MockTransport(handler))
    with embedder:
        embedder.embed_query("anything")

    assert "authorization" not in seen[0].headers


def test_a_failed_call_names_the_address_it_used():
    """A 404 is almost always the wrong address, so the message has to show it."""
    embedder = HttpEmbedder(
        OPENAI,
        "a-key-invented-for-the-tests",
        url="https://api.voyageai.com/v1",
        transport=httpx.MockTransport(lambda request: httpx.Response(404, text="Not Found")),
    )

    with pytest.raises(EmbeddingError) as failed:
        with embedder:
            embedder.embed_query("anything")

    assert "https://api.voyageai.com/v1" in failed.value.message
    assert "status 404" in failed.value.message
