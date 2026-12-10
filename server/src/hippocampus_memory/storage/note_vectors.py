"""The vectors of the notes, for a search by meaning, in a file of their own.

The search index finds a note by its words. This file lets an agent find it by
what it means: each note is cut into chunks, and each chunk keeps the vector of
its meaning. A question is turned into a vector too, and the notes whose chunks
point the same way come back first.

Like the search index, and unlike the file of documents (:mod:`.vectors`), this
one is derived: every vector comes from a note of the base. It can be deleted
at any time and is rebuilt by embedding the notes again. So a file written by
another version of the schema, or by another provider or model, is emptied and
rebuilt rather than refused. It is not in the graph, not checked by the lint,
not committed to git and not pushed by the backup.

Each note is stored with a digest of the text that was embedded. Bringing the
file up to date is comparing those digests with the notes as they are now, and
embedding only the notes that changed.

A vector is stored as float32 with unit length, so the dot product of two of
them is their cosine similarity.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..domain.errors import StorageError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS model (
    provider TEXT NOT NULL,
    name     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id     TEXT PRIMARY KEY,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    note     TEXT    NOT NULL REFERENCES notes (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text     TEXT    NOT NULL,
    vector   BLOB    NOT NULL,
    PRIMARY KEY (note, position)
);
"""

#: Version of the schema. A file of another version is emptied and rebuilt:
#: everything in it comes from the base.
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class NoteHit:
    """A note that answers a query, through the chunk that matches it best."""

    note: str
    #: The chunk that matched best.
    text: str
    #: Cosine similarity of that chunk with the query, from -1 to 1.
    score: float


class NoteVectorStore:
    """The chunks of every note and their vectors, in one SQLite file.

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
        """Create the tables, emptying a file written by another version."""
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version and version != SCHEMA_VERSION:
            self._conn.executescript(
                "DROP TABLE IF EXISTS chunks; DROP TABLE IF EXISTS notes;"
                " DROP TABLE IF EXISTS model;"
            )
        self._conn.executescript(_SCHEMA)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._conn.commit()

    # -- The model -------------------------------------------------------------

    def use_model(self, provider: str, name: str) -> bool:
        """Make sure every vector in the file comes from this model.

        A vector of one model says nothing about a vector of another, so when
        the model changed, the file is emptied and every note will be embedded
        again. Returns whether it was emptied.
        """
        with self._lock, self._conn:
            row = self._conn.execute("SELECT provider, name FROM model").fetchone()
            if row is not None and (row["provider"], row["name"]) == (provider, name):
                return False
            self._conn.execute("DELETE FROM chunks")
            self._conn.execute("DELETE FROM notes")
            self._conn.execute("DELETE FROM model")
            self._conn.execute("INSERT INTO model (provider, name) VALUES (?, ?)", (provider, name))
            return row is not None

    # -- Writing ---------------------------------------------------------------

    def digests(self) -> dict[str, str]:
        """Return the digest of the text embedded for each note."""
        with self._lock:
            rows = self._conn.execute("SELECT id, digest FROM notes").fetchall()
        return {row["id"]: row["digest"] for row in rows}

    def replace(
        self, note: str, digest: str, texts: Sequence[str], vectors: Sequence[np.ndarray]
    ) -> None:
        """Store the chunks of a note, replacing what it held before."""
        if len(texts) != len(vectors):
            raise StorageError(f"{len(texts)} chunks for {len(vectors)} vectors")
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM chunks WHERE note = ?", (note,))
            self._conn.execute(
                "INSERT OR REPLACE INTO notes (id, digest) VALUES (?, ?)", (note, digest)
            )
            self._conn.executemany(
                "INSERT INTO chunks (note, position, text, vector) VALUES (?, ?, ?, ?)",
                [
                    (note, position, text, np.asarray(vector, dtype=np.float32).tobytes())
                    for position, (text, vector) in enumerate(zip(texts, vectors, strict=True))
                ],
            )

    def forget(self, notes: Sequence[str]) -> None:
        """Delete the chunks of notes that are gone."""
        with self._lock, self._conn:
            for note in notes:
                self._conn.execute("DELETE FROM chunks WHERE note = ?", (note,))
                self._conn.execute("DELETE FROM notes WHERE id = ?", (note,))

    # -- Reading ---------------------------------------------------------------

    def count(self) -> tuple[int, int]:
        """Return how many notes and how many chunks are stored."""
        with self._lock:
            notes = self._conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
            chunks = self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return int(notes), int(chunks)

    def search(self, vector: np.ndarray, limit: int) -> list[NoteHit]:
        """Return the notes closest to ``vector``, each by its best chunk."""
        query = np.asarray(vector, dtype=np.float64)
        with self._lock:
            rows = self._conn.execute("SELECT note, text, vector FROM chunks").fetchall()
        if not rows:
            return []
        matrix = np.vstack(
            [np.frombuffer(row["vector"], dtype=np.float32).astype(np.float64) for row in rows]
        )
        if matrix.shape[1] != query.shape[0]:
            raise StorageError(
                f"the stored vectors have {matrix.shape[1]} dimensions and the query has"
                f" {query.shape[0]}"
            )
        scores = matrix @ query
        best: dict[str, NoteHit] = {}
        for position in np.argsort(-scores):
            note = rows[position]["note"]
            if note not in best:
                best[note] = NoteHit(note, rows[position]["text"], float(scores[position]))
                if len(best) >= limit:
                    break
        return list(best.values())

    def close(self) -> None:
        """Close the file."""
        with self._lock:
            self._conn.close()
