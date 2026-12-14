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
        meaning: bool | None = None,
    ) -> dict[str, Any]:
        """Search the base by words, by meaning, or by both.

        ``meaning`` left out searches by both when an embedding service is
        configured: the two rankings are merged, so a note found by its words
        and a note found by what it means both come back, and a note found by
        both comes first. ``True`` searches by meaning only, ``False`` by words
        only. Without an embedding service, or when it fails, the search uses
        the words, and says why in ``fallback`` whenever meaning was involved.
        """
        wanted = query.strip()
        if meaning is False or (meaning is None and (self.embedder is None or not wanted)):
            return super().find_notes(query, note_type, limit, persona)
        self._check_type(note_type)
        declared = self._check_persona(persona)
        asked = self._clamp(limit)
        by_meaning, reason = self._meaning_hits(wanted, note_type, declared, asked * 2)
        if reason is not None:
            result = super().find_notes(query, note_type, limit, persona)
            result.update(mode="words", fallback=reason)
            return result
        notes, _ = self.note_vectors.count()
        answer = {
            "query": query,
            "type": note_type,
            "persona": declared,
            "notes_embedded": notes,
        }
        if meaning:
            with self._lock:
                hits = self._with_passages(by_meaning[:asked], wanted)
            return {**answer, "mode": "meaning", "hits": hits}
        # Only the notes that hold every word: a free question would otherwise
        # bring every note that says "the" or "of", and drown the meaning.
        with self._lock:
            self._sync()
            by_words = self.index.search(
                query,
                note_type,
                asked * 2,
                ("persona", declared) if declared else None,
                loose=False,
            )
            hits = self._with_passages(_merge(by_words, by_meaning, asked, wanted), wanted)
        return {**answer, "mode": "hybrid", "hits": hits}

    def _meaning_hits(
        self, wanted: str, note_type: str | None, declared: str | None, asked: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Return the notes closest in meaning, or why they could not be searched."""
        if not wanted:
            return [], "the query is empty"
        if self.embedder is None:
            return [], "no embedding service is configured"
        try:
            # Outside the lock on purpose: this reaches the network.
            vector = self.embedder.embed_query(wanted)
            filtered = note_type is not None or bool(declared)
            hits = self.note_vectors.search(vector, asked * 5 if filtered else asked)
        except (EmbeddingError, StorageError) as error:
            return [], f"the search by meaning failed: {error}"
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
                        "_chunk": _without_title(hit.text, meta.title),
                    }
                )
                if len(found) >= asked:
                    break
        return found, None


def _without_title(chunk: str, title: str) -> str:
    """Return a stored chunk without the title it was embedded with."""
    head, _, rest = chunk.partition("\n\n")
    return rest if head.strip() == title.strip() and rest else chunk


#: Damping of the reciprocal rank fusion: the usual value, which keeps one
#: ranking's first place from drowning the other ranking.
_FUSION_K = 60


def _merge(
    by_words: list[dict[str, Any]], by_meaning: list[dict[str, Any]], limit: int, query: str
) -> list[dict[str, Any]]:
    """Merge two rankings of notes by reciprocal rank fusion.

    The scores of the two searches are not comparable, but their ranks are: a
    note gains ``1 / (k + rank)`` from each ranking it appears in. A note whose
    id is the query stays first, as in the search by words. The snippet comes
    from the words when they matched, since it shows them.
    """
    scores: dict[str, float] = {}
    hits: dict[str, dict[str, Any]] = {}
    for ranking in (by_words, by_meaning):
        for rank, hit in enumerate(ranking):
            scores[hit["id"]] = scores.get(hit["id"], 0.0) + 1.0 / (_FUSION_K + rank + 1)
            hits.setdefault(hit["id"], hit)
    order = sorted(scores, key=lambda note: -scores[note])
    exact = query.casefold()
    for note in order:
        if note.casefold() == exact:
            order.remove(note)
            order.insert(0, note)
            break
    return [{**hits[note], "score": round(scores[note], 6)} for note in order[:limit]]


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
