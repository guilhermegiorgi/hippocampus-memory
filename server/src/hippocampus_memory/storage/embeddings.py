"""Turning text into vectors, through whichever service the deployment chooses.

The base keeps notes; the documents that feed a search live beside it, cut into
chunks, each chunk with a vector. This module produces those vectors. It is
deliberately not tied to one company: a deployment picks a provider in its
configuration, and nothing else in the service changes.

A provider is a :class:`Provider`: an address, the shape of its request and the
name it is called by in a message. :class:`HttpEmbedder` does everything that
does not depend on the provider — batching, keeping the order of the answers,
making the vectors comparable, and turning a failure into an
:class:`~hippocampus_memory.domain.errors.EmbeddingError` that never repeats
the key. Adding a provider is writing one :class:`Provider` and listing it in
:data:`PROVIDERS`.

Two profiles come with the service:

``voyage``
    Voyage AI, which marks a document and a query differently, so that a
    question matches the passage that answers it.
``openai``
    The request shape used by OpenAI and by every service that copies it,
    among them local servers. With ``HIPPOCAMPUS_EMBEDDING_URL`` the same
    profile reaches any of them, so a deployment can keep its documents on its
    own machine.

Vectors are returned with unit length, so that the dot product of two of them
is their cosine similarity and the search needs no division.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import numpy as np

from ..domain.errors import EmbeddingError

#: Name of the setting that holds the key, quoted in messages so that whoever
#: reads one knows where to fix it. The value itself is never written anywhere.
KEY_SETTING = "HIPPOCAMPUS_EMBEDDING_API_KEY"

#: How long one call may take. A batch of chunks is slower than a question, and
#: the default of the HTTP library is too short for it.
TIMEOUT_SECONDS = 60.0

#: What a text is embedded as. A provider that tells the two apart answers a
#: question better; one that does not ignores it.
DOCUMENT = "document"
QUERY = "query"


class Embedder(Protocol):
    """What the service needs in order to turn text into vectors.

    Anything that satisfies this can be used, which is what lets the tests run
    without a network and a deployment choose its provider.
    """

    #: Name of the provider, stored with every chunk.
    provider: str
    #: Name of the model, stored with every chunk.
    model: str

    def embed_documents(self, texts: Sequence[str]) -> list[np.ndarray]:
        """Return one vector per text, in the order the texts were given."""
        ...  # pragma: no cover - protocol definition

    def embed_query(self, text: str) -> np.ndarray:
        """Return the vector of a question."""
        ...  # pragma: no cover - protocol definition


@dataclass(frozen=True)
class Provider:
    """One service that turns text into vectors."""

    #: Value of ``HIPPOCAMPUS_EMBEDDING_PROVIDER`` that selects it, and the
    #: name stored with every chunk it embedded.
    name: str
    #: How it is called in a message to a person.
    label: str
    #: Address of its endpoint, which the configuration may override.
    url: str
    #: Model used when the configuration names none.
    default_model: str
    #: Most texts sent in one request, kept well under the provider's limit.
    texts_per_request: int
    #: The body of a request, given the texts, the model and ``DOCUMENT`` or ``QUERY``.
    body: Callable[[Sequence[str], str, str], dict[str, Any]]


def _voyage_body(texts: Sequence[str], model: str, kind: str) -> dict[str, Any]:
    """The request of Voyage AI, which is told what the text is for."""
    return {"input": list(texts), "model": model, "input_type": kind, "truncation": True}


def _openai_body(texts: Sequence[str], model: str, kind: str) -> dict[str, Any]:
    """The request of OpenAI and of everything that copies it.

    It has no place for what the text is for, so ``kind`` is dropped.
    """
    return {"input": list(texts), "model": model, "encoding_format": "float"}


VOYAGE = Provider(
    name="voyage",
    label="Voyage AI",
    url="https://api.voyageai.com/v1/embeddings",
    default_model="voyage-4-large",
    texts_per_request=128,
    body=_voyage_body,
)

OPENAI = Provider(
    name="openai",
    label="the embedding service",
    url="https://api.openai.com/v1/embeddings",
    default_model="text-embedding-3-small",
    texts_per_request=128,
    body=_openai_body,
)

#: The provider used when the configuration names none. It is a default,
#: not a dependency: one setting changes it.
DEFAULT_PROVIDER = "voyage"

#: The providers the service knows by name.
PROVIDERS: dict[str, Provider] = {provider.name: provider for provider in (VOYAGE, OPENAI)}


def provider_named(name: str) -> Provider:
    """Return the provider called ``name``, or say which names exist."""
    try:
        return PROVIDERS[name]
    except KeyError:
        known = ", ".join(sorted(PROVIDERS))
        raise EmbeddingError(
            f"unknown embedding provider {name!r}: use one of {known}, and set"
            " HIPPOCAMPUS_EMBEDDING_URL to reach another service that speaks the same shape"
        ) from None


def unit(vector: Sequence[float]) -> np.ndarray:
    """Return ``vector`` scaled to length one, as float64.

    A vector of zeros has no direction and is returned unchanged, so that a
    strange answer does not become a division by zero.
    """
    array = np.asarray(vector, dtype=np.float64)
    length = float(np.linalg.norm(array))
    return array if length == 0.0 else array / length


class HttpEmbedder:
    """An embedder that calls a provider over HTTP.

    The key is given once and stays in memory: it travels in the header of each
    request, never in its body, and never appears in a message or a log. An
    empty key sends no header at all, which is what a local server that asks for
    no credential expects. ``transport`` replaces the network, which is how the
    tests run.
    """

    def __init__(
        self,
        provider: Provider,
        api_key: str,
        model: str | None = None,
        *,
        url: str | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self.provider_profile = provider
        #: Name of the provider, stored with every chunk it embedded.
        self.provider = provider.name
        #: Name of the model, stored with every chunk it embedded.
        self.model = model or provider.default_model
        self.url = url or provider.url
        self._key = api_key
        self._client = httpx.Client(transport=transport, timeout=timeout)

    # -- Embedding -------------------------------------------------------------

    def embed_documents(self, texts: Sequence[str]) -> list[np.ndarray]:
        """Return one vector per text, in the order the texts were given.

        The texts are sent in batches. Nothing is sent for an empty list.
        """
        vectors: list[np.ndarray] = []
        size = self.provider_profile.texts_per_request
        for start in range(0, len(texts), size):
            batch = list(texts[start : start + size])
            vectors.extend(self._embed(batch, DOCUMENT))
        return vectors

    def embed_query(self, text: str) -> np.ndarray:
        """Return the vector of a question, marked as one where that matters."""
        return self._embed([text], QUERY)[0]

    def _embed(self, texts: list[str], kind: str) -> list[np.ndarray]:
        """Send one request and return its vectors, checked against the texts."""
        payload = self.provider_profile.body(texts, self.model, kind)
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        try:
            response = self._client.post(self.url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise EmbeddingError(
                f"{self.provider_profile.label} could not be reached: {self._safe(str(exc))}"
            ) from exc
        if response.status_code != 200:
            raise self._refusal(response)
        return self._vectors(response, texts)

    # -- Reading the answer ----------------------------------------------------

    def _vectors(self, response: httpx.Response, texts: list[str]) -> list[np.ndarray]:
        """Turn the answer into vectors, refusing anything that does not fit."""
        try:
            data = response.json()["data"]
            pairs = [(int(item["index"]), item["embedding"]) for item in data]
        except (ValueError, KeyError, TypeError) as exc:
            raise EmbeddingError(
                f"{self.provider_profile.label} answered with something other than embeddings"
            ) from exc
        if len(pairs) != len(texts):
            raise EmbeddingError(
                f"{self.provider_profile.label} returned {len(pairs)} vectors for"
                f" {len(texts)} texts"
            )
        # The answer may come in any order: each vector carries the position of
        # the text it belongs to, and that is what puts it back in place.
        ordered = [vector for _, vector in sorted(pairs, key=lambda pair: pair[0])]
        sizes = {len(vector) for vector in ordered}
        if len(sizes) > 1:
            raise EmbeddingError(
                f"{self.provider_profile.label} returned vectors of different lengths:"
                f" {sorted(sizes)}"
            )
        return [unit(vector) for vector in ordered]

    def _refusal(self, response: httpx.Response) -> EmbeddingError:
        """Turn a failed call into an error that says what to do about it."""
        reason = self._reason(response)
        if response.status_code in (401, 403):
            return EmbeddingError(
                f"{self.provider_profile.label} refused the credential: check"
                f" {KEY_SETTING}. It answered: {reason}"
            )
        # The address is named on purpose: it is not a secret, and a 404 is
        # almost always HIPPOCAMPUS_EMBEDDING_URL pointing at the base address
        # of the provider instead of at its endpoint.
        return EmbeddingError(
            f"{self.provider_profile.label} answered with status"
            f" {response.status_code} at {self.url}: {reason}"
        )

    def _reason(self, response: httpx.Response) -> str:
        """Return what the provider said, short and without the key."""
        try:
            body = response.json()
        except ValueError:
            return self._safe(response.text.strip()[:200]) or "no reason given"
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict) and error.get("message"):
                return self._safe(str(error["message"])[:200])
            for field in ("detail", "message", "error"):
                if isinstance(body.get(field), str):
                    return self._safe(body[field][:200])
        return self._safe(str(body)[:200])

    def _safe(self, text: str) -> str:
        """Return ``text`` with the key taken out, however it got there."""
        return text.replace(self._key, "[redacted]") if self._key else text

    # -- Lifetime --------------------------------------------------------------

    def close(self) -> None:
        """Close the connections to the provider."""
        self._client.close()

    def __enter__(self) -> HttpEmbedder:
        return self

    def __exit__(self, *exception: object) -> None:
        self.close()
