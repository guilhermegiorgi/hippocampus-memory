"""Tests for the client of Voyage AI, the service that turns text into vectors."""

import json

import httpx
import numpy as np
import pytest

from hippocampus_memory.domain.errors import EmbeddingError
from hippocampus_memory.storage.embeddings import KEY_SETTING, unit
from hippocampus_memory.storage.voyage import (
    DEFAULT_EMBEDDING_MODEL,
    TEXTS_PER_REQUEST,
    VoyageEmbedder,
)

#: Invented for the tests. No real key ever enters the repository.
KEY = "a-key-invented-for-the-tests"


def voyage(handler) -> VoyageEmbedder:
    """An embedder whose every request goes to ``handler``, with no network."""
    return VoyageEmbedder(KEY, transport=httpx.MockTransport(handler))


def answering(vector_for) -> object:
    """Return a handler that answers each text with ``vector_for(text)``."""

    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"object": "embedding", "embedding": vector_for(text), "index": position}
                    for position, text in enumerate(texts)
                ],
                "model": DEFAULT_EMBEDDING_MODEL,
                "usage": {"total_tokens": 8},
            },
        )

    return handler


def sent(handler) -> tuple[object, list[dict]]:
    """Return ``handler`` wrapped so that every request body is kept in a list."""
    bodies: list[dict] = []

    def recording(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return handler(request)  # type: ignore[return-value, operator]

    return recording, bodies


def length_of(text: str) -> list[float]:
    """A vector that depends on the text: its length, on a second axis."""
    return [float(len(text)), 1.0]


def expected(text: str) -> list[float]:
    """The vector of ``text`` as the caller gets it: the answer, scaled to length one."""
    return list(unit(length_of(text)))


def test_texts_are_sent_as_documents_with_the_key_in_the_header():
    recording, bodies = sent(answering(length_of))
    client = voyage(recording)

    vectors = client.embed_documents(["Renew the contract.", "Call Acme."])

    assert bodies == [
        {
            "input": ["Renew the contract.", "Call Acme."],
            "model": "voyage-4-large",
            "input_type": "document",
            "truncation": True,
        }
    ]
    assert [list(vector) for vector in vectors] == [
        expected("Renew the contract."),
        expected("Call Acme."),
    ]


def test_the_request_reaches_voyage_ai_and_carries_the_key_only_in_its_header():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"object": "list", "data": []})

    client = voyage(handler)
    with pytest.raises(EmbeddingError):
        client.embed_documents(["Renew the contract."])

    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.voyageai.com/v1/embeddings"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in request.content.decode()


def test_a_query_is_marked_as_a_query_and_comes_back_as_one_vector():
    recording, bodies = sent(answering(length_of))

    vector = voyage(recording).embed_query("How is a contract renewed?")

    assert bodies[0]["input"] == ["How is a contract renewed?"]
    assert bodies[0]["input_type"] == "query"
    assert list(vector) == expected("How is a contract renewed?")


def test_nothing_is_sent_for_no_texts():
    recording, bodies = sent(answering(length_of))

    assert voyage(recording).embed_documents([]) == []
    assert bodies == []


def test_a_long_list_is_sent_in_batches_and_comes_back_in_order():
    recording, bodies = sent(answering(length_of))
    texts = [f"paragraph {number}" for number in range(TEXTS_PER_REQUEST * 2 + 3)]

    vectors = voyage(recording).embed_documents(texts)

    assert [len(body["input"]) for body in bodies] == [TEXTS_PER_REQUEST, TEXTS_PER_REQUEST, 3]
    assert [vector[0] for vector in vectors] == [expected(text)[0] for text in texts]


def test_the_vectors_follow_their_index_and_not_their_place_in_the_answer():
    def shuffled(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"object": "embedding", "embedding": length_of(text), "index": position}
                    for position, text in reversed(list(enumerate(texts)))
                ],
            },
        )

    vectors = voyage(shuffled).embed_documents(["one", "three", "four"])

    assert [vector[0] for vector in vectors] == [
        expected(text)[0] for text in ("one", "three", "four")
    ]


def test_the_vectors_have_unit_length():
    client = voyage(answering(lambda text: [3.0 * len(text), 4.0 * len(text)]))

    vectors = client.embed_documents(["a", "longer"])

    assert [np.round(np.linalg.norm(vector), decimals=12) for vector in vectors] == [1.0, 1.0]
    assert list(np.round(vectors[0], decimals=12)) == [0.6, 0.8]


def test_a_refused_key_is_reported_without_the_key():
    client = voyage(lambda request: httpx.Response(401, json={"detail": "Invalid API key."}))

    with pytest.raises(EmbeddingError) as refused:
        client.embed_documents(["Renew the contract."])

    assert refused.value.code == "embedding_error"
    assert "Voyage AI refused the credential" in refused.value.message
    assert KEY_SETTING in refused.value.message
    assert KEY not in refused.value.message
    assert refused.value.details is None


@pytest.mark.parametrize("status", [400, 429, 500])
def test_a_failed_call_is_reported_with_its_status_and_reason(status: int):
    client = voyage(lambda request: httpx.Response(status, json={"detail": "Too many requests."}))

    with pytest.raises(EmbeddingError) as failed:
        client.embed_documents(["Renew the contract."])

    assert f"Voyage AI answered with status {status}" in failed.value.message
    assert "Too many requests." in failed.value.message


def test_the_reason_never_repeats_the_key():
    client = voyage(lambda request: httpx.Response(400, json={"detail": f"Bad key: {KEY}"}))

    with pytest.raises(EmbeddingError) as failed:
        client.embed_documents(["Renew the contract."])

    assert KEY not in failed.value.message
    assert "[redacted]" in failed.value.message


def test_an_unreachable_service_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(EmbeddingError, match="could not be reached"):
        voyage(handler).embed_documents(["Renew the contract."])


def test_an_answer_that_does_not_match_the_request_is_reported():
    client = voyage(lambda request: httpx.Response(200, json={"object": "list", "data": []}))
    ragged = voyage(answering(lambda text: [1.0] * (len(text) % 2 + 1)))

    with pytest.raises(EmbeddingError, match="0 vectors for 2 texts"):
        client.embed_documents(["one", "two"])
    with pytest.raises(EmbeddingError, match="different lengths"):
        ragged.embed_documents(["a", "bb"])
    with pytest.raises(EmbeddingError, match="other than embeddings"):
        voyage(lambda request: httpx.Response(200, json={"object": "list"})).embed_documents(["a"])


def test_the_key_closes_its_connections():
    recording, _ = sent(answering(length_of))
    client = voyage(recording)

    with client as embedder:
        assert embedder is client
        embedder.embed_documents(["Renew the contract."])

    assert client._client.is_closed
