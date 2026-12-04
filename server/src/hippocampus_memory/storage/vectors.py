"""The chunks of documents and their vectors, in a file of their own.

A base holds notes: written by an agent, linked, searchable, small enough to
read. Documents are another matter — a PDF, a dataset, a long report. They are
not notes and must never become notes, so they are kept here: cut into chunks,
each chunk with the vector of its meaning, in a SQLite file beside the base.

Being outside the base is the point. The chunks are not in the search index,
not in the graph, not checked by the lint, not committed to git and not pushed
by the backup. They follow the precedent of the inbox (:mod:`.inbox`) and of
the agents created through the service (:mod:`.agents`): state of the service,
in its own file. What is worth keeping from a document goes in a note, written
by an agent, which points at the document.

Unlike the search index, this file cannot be rebuilt from the base: the chunks
come from documents that live outside it. Losing it means ingesting the
documents again, so keep the data folder on a volume.

A vector is stored as float32, which is accurate enough for a comparison of
direction and half the size. Every vector is written with unit length, so the
dot product of two of them is their cosine similarity.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..domain.errors import StorageError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id          TEXT    PRIMARY KEY,
    title       TEXT    NOT NULL DEFAULT '',
    source      TEXT    NOT NULL DEFAULT '',
    note        TEXT    NOT NULL DEFAULT '',
    agent       TEXT    NOT NULL DEFAULT '',
    provider    TEXT    NOT NULL DEFAULT '',
    model       TEXT    NOT NULL DEFAULT '',
    dimensions  INTEGER NOT NULL DEFAULT 0,
    chunks      INTEGER NOT NULL DEFAULT 0,
    ingested_at TEXT    NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chunks (
    document  TEXT    NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    position  INTEGER NOT NULL,
    text      TEXT    NOT NULL,
    vector    BLOB    NOT NULL,
    provider  TEXT    NOT NULL DEFAULT '',
    model     TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (document, position)
);
CREATE INDEX IF NOT EXISTS chunks_model ON chunks (provider, model);
"""

#: Version of the schema. A file of another version is refused rather than
#: emptied: unlike the search index, this one cannot be rebuilt from the base.
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Document:
    """A document that was ingested, without its chunks."""

    id: str
    title: str
    source: str
    note: str
    #: Id of the agent that ingested it.
    agent: str
    provider: str
    model: str
    dimensions: int
    chunks: int
    ingested_at: str

    def to_dict(self) -> dict[str, Any]:
        """Return the document as callers receive it."""
        return {
            "document": self.id,
            "title": self.title or None,
            "source": self.source or None,
            "note": self.note or None,
            "agent": self.agent,
            "provider": self.provider,
            "model": self.model,
            "dimensions": self.dimensions,
            "chunks": self.chunks,
            "ingested_at": self.ingested_at,
        }


@dataclass(frozen=True)
class Hit:
    """One chunk that answers a query, with how well it matches."""

    document: str
    position: int
    text: str
    title: str
    source: str
    note: str
    #: Cosine similarity with the query, from -1 to 1. Higher is closer.
    score: float

    def to_dict(self) -> dict[str, Any]:
        """Return the hit as callers receive it."""
        return {
            "document": self.document,
            "position": self.position,
            "text": self.text,
            "title": self.title or None,
            "source": self.source or None,
            "note": self.note or None,
            "score": round(self.score, 6),
        }


class VectorStore:
    """The chunks of every ingested document, in one SQLite file.

    With ``path`` set to ``None`` the chunks live in memory only, which is what
    a test or an embedded service wants.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        target = str(self.path) if self.path is not None else ":memory:"
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._prepare()

    def _prepare(self) -> None:
        """Create the tables, refusing a file written by another version."""
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version and version != SCHEMA_VERSION:
            raise StorageError(
                f"the file of chunks {self.path} was written by version {version} of the"
                f" schema, and this service uses version {SCHEMA_VERSION}. It cannot be"
                " rebuilt from the base: move it aside and ingest the documents again"
            )
        self._conn.executescript(_SCHEMA)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._conn.commit()

    # -- Writing ---------------------------------------------------------------

    def replace(
        self,
        document: Document,
        texts: Sequence[str],
        vectors: Sequence[np.ndarray],
    ) -> Document:
        """Store the chunks of a document, replacing what it held before.

        Everything happens in one transaction, and the caller embeds before
        calling: a document keeps its previous chunks until the new ones are
        ready, and never ends up holding both.
        """
        if len(texts) != len(vectors):
            raise StorageError(f"{len(texts)} chunks for {len(vectors)} vectors")
        stored = Document(**{**document.__dict__, "chunks": len(texts)})
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM chunks WHERE document = ?", (document.id,))
            self._conn.execute("DELETE FROM documents WHERE id = ?", (document.id,))
            self._conn.execute(
                "INSERT INTO documents (id, title, source, note, agent, provider, model,"
                " dimensions, chunks, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    stored.id,
                    stored.title,
                    stored.source,
                    stored.note,
                    stored.agent,
                    stored.provider,
                    stored.model,
                    stored.dimensions,
                    stored.chunks,
                    stored.ingested_at,
                ),
            )
            self._conn.executemany(
                "INSERT INTO chunks (document, position, text, vector, provider, model)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        stored.id,
                        position,
                        text,
                        np.asarray(vector, dtype=np.float32).tobytes(),
                        stored.provider,
                        stored.model,
                    )
                    for position, (text, vector) in enumerate(zip(texts, vectors, strict=True))
                ],
            )
        return stored

    def forget(self, document_id: str) -> bool:
        """Delete a document and its chunks. Returns whether it was there."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM chunks WHERE document = ?", (document_id,))
            cursor = self._conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            return cursor.rowcount > 0

    # -- Reading ---------------------------------------------------------------

    def get(self, document_id: str) -> Document | None:
        """Return one document, without its chunks, or ``None``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
        return self._document(row) if row is not None else None

    def documents(self, limit: int = 100) -> list[Document]:
        """Return the documents that were ingested, the most recent first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM documents ORDER BY ingested_at DESC, id ASC LIMIT ?", (limit,)
            ).fetchall()
        return [self._document(row) for row in rows]

    def count(self) -> tuple[int, int]:
        """Return how many documents and how many chunks are stored."""
        with self._lock:
            documents = self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return int(documents), int(chunks)

    def search(
        self,
        vector: np.ndarray,
        *,
        provider: str,
        model: str,
        limit: int = 5,
        document: str | None = None,
    ) -> list[Hit]:
        """Return the chunks closest to ``vector``, the closest first.

        Only chunks embedded by the same provider and the same model are
        compared: a vector of one model says nothing about a vector of another.
        With ``document``, the search stays inside that one document.
        """
        query = np.asarray(vector, dtype=np.float64)
        sql = (
            "SELECT c.document, c.position, c.text, c.vector,"
            " d.title, d.source, d.note"
            " FROM chunks c JOIN documents d ON d.id = c.document"
            " WHERE c.provider = ? AND c.model = ?"
        )
        parameters: list[Any] = [provider, model]
        if document is not None:
            sql += " AND c.document = ?"
            parameters.append(document)
        with self._lock:
            rows = self._conn.execute(sql, parameters).fetchall()
        if not rows:
            return []
        matrix = np.vstack(
            [np.frombuffer(row["vector"], dtype=np.float32).astype(np.float64) for row in rows]
        )
        if matrix.shape[1] != query.shape[0]:
            raise StorageError(
                f"the stored chunks have {matrix.shape[1]} dimensions and the query has"
                f" {query.shape[0]}: the model changed, so ingest the documents again"
            )
        # Both sides have unit length, so the dot product is the cosine.
        scores = matrix @ query
        best = np.argsort(-scores)[:limit]
        return [
            Hit(
                document=rows[position]["document"],
                position=int(rows[position]["position"]),
                text=rows[position]["text"],
                title=rows[position]["title"],
                source=rows[position]["source"],
                note=rows[position]["note"],
                score=float(scores[position]),
            )
            for position in best
        ]

    @staticmethod
    def _document(row: sqlite3.Row) -> Document:
        """Turn a row into a document."""
        return Document(
            id=row["id"],
            title=row["title"],
            source=row["source"],
            note=row["note"],
            agent=row["agent"],
            provider=row["provider"],
            model=row["model"],
            dimensions=int(row["dimensions"]),
            chunks=int(row["chunks"]),
            ingested_at=row["ingested_at"],
        )

    def close(self) -> None:
        """Close the file."""
        with self._lock:
            self._conn.close()
