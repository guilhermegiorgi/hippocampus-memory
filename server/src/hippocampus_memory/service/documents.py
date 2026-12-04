"""Searching documents by meaning, beside the base and never inside it.

A base holds notes. Documents — a PDF, a dataset, a long report — are too big
and too raw to be notes, and turning them into notes would drown the graph in
text nobody wrote. They are ingested here instead: cut into chunks, each chunk
with the vector of its meaning, in a file of its own (:mod:`..storage.vectors`).
An agent asks a question and gets back the passages that answer it, with the
document and the score. What is worth keeping from a document is then written
as a note, by an agent, pointing at the document.

Three rules hold this apart from the base:

- **A chunk is never a note.** It is not in the search index, not in the graph,
  not checked by the lint and not committed to git.
- **The raw document stays outside.** The service keeps the text of the chunks
  so it can show what matched, and a ``source`` saying where the document is.
- **A credential never leaves.** The text is scanned before it is sent to the
  embedding provider, so an ingested document cannot carry a key out.

Embedding reaches a service over the network, which is slow. The lock every
other operation holds is therefore never held while it happens: the text is
checked, then embedded, then written. A document keeps its old chunks until the
new ones are ready.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from ..domain.errors import (
    BadRequestError,
    EmbeddingError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
)
from ..domain.identity import Agent, Role
from ..rules.secrets import find_secrets
from ..storage.embeddings import KEY_SETTING
from ..storage.vectors import Document
from .inbox import InboxOperations

#: What may name a document: the shape of a note id, so that the two are read
#: the same way, with dots allowed for a file name.
_DOCUMENT_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{1,120}$")

#: Where a paragraph is cut when it alone is longer than a chunk.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def cut_into_chunks(text: str, size: int) -> list[str]:
    """Cut ``text`` into chunks of about ``size`` characters.

    Paragraphs are kept whole and packed together until the next one would not
    fit, because a paragraph is where a thought ends. A paragraph longer than
    ``size`` on its own is cut between sentences, and a sentence longer still
    is cut where it must be.
    """
    chunks: list[str] = []
    current = ""
    for paragraph in (block.strip() for block in re.split(r"\n\s*\n", text)):
        if not paragraph:
            continue
        for piece in _split_long(paragraph, size):
            if not current:
                current = piece
            elif len(current) + 2 + len(piece) <= size:
                current = f"{current}\n\n{piece}"
            else:
                chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks


def _split_long(paragraph: str, size: int) -> list[str]:
    """Cut one paragraph that does not fit, between sentences where possible."""
    if len(paragraph) <= size:
        return [paragraph]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(paragraph):
        while len(sentence) > size:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:size])
            sentence = sentence[size:]
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= size:
            current = f"{current} {sentence}"
        else:
            pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return pieces


class DocumentOperations(InboxOperations):
    """Ingesting documents, and searching them by meaning."""

    # -- Helpers ---------------------------------------------------------------

    def _embedder(self) -> Any:
        """Return what turns text into vectors, or say how to configure it."""
        if self.embedder is None:
            raise EmbeddingError(
                "no embedding service is configured, so documents cannot be ingested or"
                f" searched. Set {KEY_SETTING} in the environment of the service. Notes,"
                " tasks and everything else work without it"
            )
        return self.embedder

    @staticmethod
    def _check_id(document: str) -> str:
        """Check the name of a document and return it."""
        name = document.strip()
        if not _DOCUMENT_ID.match(name):
            raise BadRequestError(
                f"invalid document id {document!r}: use 2 to 121 lowercase letters, digits,"
                " dots, hyphens or underscores, starting with a letter or a digit"
            )
        return name

    def _check_text(self, texts: Sequence[str]) -> None:
        """Refuse a document that is empty, too large or holds a credential."""
        joined = "\n\n".join(texts)
        if not joined.strip():
            raise BadRequestError("the document is empty")
        size = len(joined.encode("utf-8"))
        if size > self.limits.max_document_bytes:
            raise BadRequestError(
                f"the document has {size} bytes: the limit is"
                f" {self.limits.max_document_bytes}. Send it in parts, one document each"
            )
        longest = max((len(piece) for piece in texts), default=0)
        if longest > self.limits.max_chunk_characters:
            raise BadRequestError(
                f"a chunk has {longest} characters: the limit is"
                f" {self.limits.max_chunk_characters}. Cut the document into smaller chunks,"
                " or send the whole text and let the service cut it"
            )
        if len(texts) > self.limits.max_document_chunks:
            raise BadRequestError(
                f"the document has {len(texts)} chunks: the limit is"
                f" {self.limits.max_document_chunks}"
            )
        findings = find_secrets(joined)
        if findings:
            raise InvalidContentError(
                "the document looks like it holds a credential, and ingesting it would send"
                " that to the embedding service: take the credential out first",
                details=[{"pattern": f.pattern, "line": f.line} for f in findings],
            )

    def _check_note(self, note: str | None) -> str:
        """Check that ``note``, when given, is a note that exists."""
        if note is None or not note.strip():
            return ""
        wanted = note.strip().strip("[]")
        with self._lock:
            self._sync()
            if self.index.resolve(wanted) is None:
                raise NotFoundError(
                    f"no note has the id {wanted!r}: a document points at a note that exists,"
                    " or at none"
                )
        return wanted

    # -- Ingesting -------------------------------------------------------------

    def ingest_document(
        self,
        agent: Agent,
        document: str,
        text: str | None = None,
        chunks: Sequence[str] | None = None,
        *,
        title: str | None = None,
        source: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Store a document so that it can be searched by meaning.

        Give ``text`` to have the service cut it into chunks at the paragraphs,
        or ``chunks`` when the caller already cut it, which is what a PDF reader
        or a table does. Ingesting a document that is already there replaces
        what it held, so re-ingesting a corrected document is safe.

        The raw file is not stored: ``source`` says where it lives, and ``note``
        points at the note that distils it.
        """
        name = self._check_id(document)
        if (text is None) == (chunks is None):
            raise BadRequestError("give either text or chunks, not both and not neither")
        pieces = (
            [piece.strip() for piece in chunks if piece.strip()]
            if chunks is not None
            else cut_into_chunks(text or "", self.limits.chunk_characters)
        )
        self._check_text(pieces)
        linked = self._check_note(note)
        embedder = self._embedder()
        # Outside the lock on purpose: this reaches the network, and no agent
        # should wait on a note while a document is being embedded.
        vectors = embedder.embed_documents(pieces)
        if not vectors:
            raise EmbeddingError("the embedding service returned nothing for this document")
        stored = self.vectors.replace(
            Document(
                id=name,
                title=(title or "").strip(),
                source=(source or "").strip(),
                note=linked,
                agent=agent.id,
                provider=embedder.provider,
                model=embedder.model,
                dimensions=len(vectors[0]),
                chunks=len(pieces),
                ingested_at=self._iso(),
            ),
            pieces,
            vectors,
        )
        return {"document": stored.to_dict()}

    # -- Searching -------------------------------------------------------------

    def search_documents(
        self,
        agent: Agent,
        query: str,
        limit: int = 5,
        document: str | None = None,
    ) -> dict[str, Any]:
        """Return the chunks that answer ``query``, the closest first.

        Only chunks embedded by the provider and the model configured now are
        compared, because a vector of one model says nothing about a vector of
        another. With ``document``, the search stays inside that one document.
        """
        wanted = query.strip()
        if not wanted:
            raise BadRequestError("the query is empty")
        if limit < 1:
            raise BadRequestError("the limit must be at least 1")
        embedder = self._embedder()
        asked = min(limit, self.limits.max_document_hits)
        vector = embedder.embed_query(wanted)
        hits = self.vectors.search(
            vector,
            provider=embedder.provider,
            model=embedder.model,
            limit=asked,
            document=self._check_id(document) if document else None,
        )
        return {
            "query": wanted,
            "provider": embedder.provider,
            "model": embedder.model,
            "hits": [hit.to_dict() for hit in hits],
            "count": len(hits),
        }

    def list_documents(self, agent: Agent, limit: int = 100) -> dict[str, Any]:
        """Return the documents that were ingested, the most recent first."""
        if limit < 1:
            raise BadRequestError("the limit must be at least 1")
        documents = self.vectors.documents(limit)
        total, chunks = self.vectors.count()
        return {
            "documents": [item.to_dict() for item in documents],
            "count": len(documents),
            "total": total,
            "chunks": chunks,
        }

    def forget_document(self, agent: Agent, document: str) -> dict[str, Any]:
        """Delete a document and its chunks.

        The agent that ingested it may delete it, and so may the owner and the
        curator. One collaborator does not delete what another ingested.
        """
        name = self._check_id(document)
        existing = self.vectors.get(name)
        if existing is None:
            raise NotFoundError(f"no document {name!r} was ingested")
        if agent.role not in (Role.OWNER, Role.CURATOR) and existing.agent != agent.id:
            raise PermissionDeniedError(
                f"the document {name!r} was ingested by {existing.agent!r}: a collaborator"
                " deletes only what it ingested. Ask the owner or the curator"
            )
        self.vectors.forget(name)
        return {"document": name, "forgotten": True, "chunks": existing.chunks}
