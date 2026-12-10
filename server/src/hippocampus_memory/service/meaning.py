"""Finding notes by what they mean, not only by their words.

The search index finds a note that holds the words of a query. An agent often
asks in other words than the note uses: "was the database left open?" for a
note about a Postgres port. With an embedding service configured, every note
is also kept as vectors (:mod:`..storage.note_vectors`), and ``find_notes`` can
rank the notes by how close they are to the meaning of the question.

Three rules keep this from getting in the way:

- **It is derived.** The vectors come from the notes and can be deleted and
  rebuilt; the base is whole without them.
- **It never slows a write down.** Embedding reaches a service over the
  network, so no write waits for it. A worker brings the vectors up to date
  after the writes, outside the lock every operation holds, by comparing a
  digest of each note with the digest stored with its vectors.
- **It never fails a search.** Without an embedding service, or when it does
  not answer, the search falls back to the words and says so.

A note that looks like it holds a credential is never sent to the embedding
service, even though a note should never hold one: a file may have been edited
by hand or merged from the remote without passing the rules of a write.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import Any

from ..domain.errors import EmbeddingError, StorageError
from ..rules.secrets import find_secrets
from .documents import cut_into_chunks
from .memory import MemoryOperations

logger = logging.getLogger(__name__)

#: How many chunks are sent to the embedding service at once.
_BATCH_CHUNKS = 64

#: How long the worker waits after a write before it embeds, so that a burst
#: of writes is embedded once.
_DELAY_SECONDS = 5.0

#: How often the worker looks for changes nobody told it about, such as files
#: merged from the remote or edited by hand.
_PERIOD_SECONDS = 600.0

#: Longest snippet returned with a hit.
_SNIPPET_CHARACTERS = 300


def _embedded_text(title: str, aliases: list[str], body: str) -> str:
    """Return the text of a note that is embedded: its names, then its body."""
    names = title + (f" ({', '.join(aliases)})" if aliases else "")
    return f"{names}\n\n{body.strip()}"


class MeaningOperations(MemoryOperations):
    """Keeping the vectors of the notes, and searching the notes by meaning."""

    def refresh_note_vectors(self) -> dict[str, Any]:
        """Bring the vectors of the notes up to date with the base.

        Only notes whose text changed since they were embedded are sent to the
        embedding service, and the vectors of notes that are gone are deleted.
        Safe to call at any time; a second call waits for the first.
        """
        embedder = self.embedder
        if embedder is None:
            return {"enabled": False}
        with self._refreshing_notes:
            if self.note_vectors.use_model(embedder.provider, embedder.model):
                logger.info("The embedding model changed: every note will be embedded again.")
            stored = self.note_vectors.digests()
            pending: list[tuple[str, str, str, str]] = []
            present: set[str] = set()
            with self._lock:
                self._sync()
                for meta in self.index.all():
                    note = self.base.load(meta.relative_path)
                    text = _embedded_text(note.title, note.aliases, note.body)
                    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    present.add(note.id)
                    if stored.get(note.id) != digest:
                        pending.append((note.id, digest, note.title, note.body))
            gone = [note for note in stored if note not in present]
            self.note_vectors.forget(gone)
            embedded = skipped = 0
            batch: list[tuple[str, str, list[str]]] = []
            size = 0
            for note_id, digest, title, body in pending:
                if find_secrets(f"{title}\n{body}"):
                    # Never sent out. Its old vectors go too, since they no
                    # longer describe the note.
                    self.note_vectors.forget([note_id])
                    skipped += 1
                    continue
                chunks = [
                    f"{title}\n\n{chunk}"
                    for chunk in cut_into_chunks(body, self.limits.chunk_characters)
                ] or [title]
                batch.append((note_id, digest, chunks))
                size += len(chunks)
                if size >= _BATCH_CHUNKS:
                    embedded += self._embed_batch(batch)
                    batch, size = [], 0
            if batch:
                embedded += self._embed_batch(batch)
            notes, chunks = self.note_vectors.count()
            return {
                "enabled": True,
                "embedded": embedded,
                "removed": len(gone),
                "skipped": skipped,
                "notes": notes,
                "chunks": chunks,
            }

    def _embed_batch(self, batch: list[tuple[str, str, list[str]]]) -> int:
        """Embed the chunks of several notes in one call and store them."""
        texts = [chunk for _, _, chunks in batch for chunk in chunks]
        vectors = self.embedder.embed_documents(texts)
        start = 0
        for note_id, digest, chunks in batch:
            end = start + len(chunks)
            self.note_vectors.replace(note_id, digest, chunks, vectors[start:end])
            start = end
        return len(batch)

    def find_notes(
        self,
        query: str,
        note_type: str | None = None,
        limit: int = 20,
        persona: str | None = None,
        meaning: bool = False,
    ) -> dict[str, Any]:
        """Search the base by words, or by meaning with ``meaning``.

        By meaning, a hit is a note whose text is close to the meaning of the
        query, with the passage that matched best as its snippet and the cosine
        similarity as its score. Without an embedding service, or when it fails,
        the search falls back to the words and says why in ``fallback``.
        """
        if not meaning:
            return super().find_notes(query, note_type, limit, persona)
        wanted = query.strip()
        reason = None
        hits: list[Any] = []
        if not wanted:
            reason = "the query is empty"
        elif self.embedder is None:
            reason = "no embedding service is configured"
        else:
            self._check_type(note_type)
            declared = self._check_persona(persona)
            asked = self._clamp(limit)
            try:
                # Outside the lock on purpose: this reaches the network.
                vector = self.embedder.embed_query(wanted)
                filtered = note_type is not None or bool(declared)
                hits = self.note_vectors.search(vector, asked * 5 if filtered else asked)
            except (EmbeddingError, StorageError) as error:
                reason = f"the search by meaning failed: {error}"
        if reason is not None:
            result = super().find_notes(query, note_type, limit, persona)
            result.update(mode="words", fallback=reason)
            return result
        found: list[dict[str, Any]] = []
        with self._lock:
            self._sync()
            for hit in hits:
                meta = self.index.resolve(hit.note)
                if meta is None or meta.id != hit.note:
                    continue
                if note_type is not None and meta.type != note_type:
                    continue
                if declared and self.base.load(meta.relative_path).persona != declared:
                    continue
                found.append(
                    {
                        "id": meta.id,
                        "type": meta.type,
                        "path": meta.relative_path,
                        "title": meta.title,
                        "score": round(hit.score, 6),
                        "snippet": " ".join(hit.text.split())[:_SNIPPET_CHARACTERS],
                    }
                )
                if len(found) >= asked:
                    break
        notes, _ = self.note_vectors.count()
        return {
            "query": query,
            "type": note_type,
            "persona": declared,
            "mode": "meaning",
            "notes_embedded": notes,
            "hits": found,
        }


class NoteVectorWorker:
    """Keeps the vectors of the notes up to date, in a thread of its own.

    It is woken after each commit, waits a few seconds so that a burst of writes
    is embedded once, and also looks on its own every few minutes for changes it
    was not told about.
    """

    def __init__(
        self,
        service: MeaningOperations,
        delay: float = _DELAY_SECONDS,
        period: float = _PERIOD_SECONDS,
    ) -> None:
        self.service = service
        self.delay = delay
        self.period = period
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the thread. The first refresh, which may embed the whole base, runs at once."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="hippocampus-meaning", daemon=True)
        self._thread.start()
        self._wake.set()

    def request(self, *_: object) -> None:
        """Ask for a refresh soon. Called after every commit."""
        self._wake.set()

    def stop(self) -> None:
        """Stop the thread, without waiting for a refresh to finish."""
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=self.period)
            if self._stop.is_set():
                return
            time.sleep(self.delay)
            self._wake.clear()
            try:
                outcome = self.service.refresh_note_vectors()
                if outcome.get("embedded") or outcome.get("removed"):
                    logger.info("Note vectors refreshed: %s", outcome)
            except Exception:  # noqa: BLE001 - the worker must survive any failure
                logger.exception("Refreshing the vectors of the notes failed; will try again.")
