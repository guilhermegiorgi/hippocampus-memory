"""Voyage AI as an embedding provider.

This is one profile of :mod:`.embeddings`, not a dependency of the service: the
provider is chosen in the configuration, and this module is what
``HIPPOCAMPUS_EMBEDDING_PROVIDER=voyage`` selects. It is kept in a file of its
own so that the shape of one provider's request never leaks into the rest.

Voyage is told whether a text is a document being stored or a question being
asked, which makes a question match the passage that answers it. A document is
searched only among chunks embedded by the same provider and the same model, so
changing either means ingesting the documents again.
"""

from __future__ import annotations

import httpx

from .embeddings import VOYAGE, HttpEmbedder

#: The model used when the configuration names none.
DEFAULT_EMBEDDING_MODEL = VOYAGE.default_model

#: Most texts sent in one request. Voyage accepts far more; a small batch keeps
#: one failed call from costing much and stays well inside the token limit.
TEXTS_PER_REQUEST = VOYAGE.texts_per_request

#: Address of the endpoint.
EMBEDDINGS_URL = VOYAGE.url


class VoyageEmbedder(HttpEmbedder):
    """An embedder that calls Voyage AI."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_EMBEDDING_MODEL,
        *,
        url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(VOYAGE, api_key, model, url=url, transport=transport)
