"""Derived search index: the registry of notes plus SQLite full-text search.

The index is a cache built from the files of the base. It can be deleted and
rebuilt at any time, because the files remain the source of truth. It gives the
service two things: a lookup from note ``id`` to file, so that reading a note
does not walk the whole base, and a full-text search with ranking and snippets.

Change detection uses each file's modification time and size. A refresh reads
only the files that changed since the last refresh, so it is cheap to call
before every operation, and it picks up edits made outside the service.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.notes import Note
from ..domain.words import fold, stem
from .base import BrainBase, FileEntry

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_SNIPPET_WIDTH = 30

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id           TEXT    NOT NULL,
    relative_path TEXT PRIMARY KEY,
    type         TEXT    NOT NULL DEFAULT '',
    title        TEXT    NOT NULL DEFAULT '',
    aliases      TEXT    NOT NULL DEFAULT '',
    author       TEXT    NOT NULL DEFAULT '',
    mtime_ns     INTEGER NOT NULL,
    size         INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS notes_id ON notes (id);
CREATE TABLE IF NOT EXISTS notes_text (
    relative_path TEXT PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    aliases       TEXT NOT NULL DEFAULT '',
    body          TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS note_fields (
    relative_path TEXT    NOT NULL,
    name          TEXT    NOT NULL,
    value         TEXT    NOT NULL,
    PRIMARY KEY (relative_path, name, value)
);
CREATE INDEX IF NOT EXISTS note_fields_lookup ON note_fields (name, value);
"""

#: Version of the schema. A file of another version is emptied and rebuilt:
#: the index is derived from the files, so nothing is lost.
SCHEMA_VERSION = 2

#: Tables emptied when a file of an older schema is opened.
_ALL_TABLES = ("notes", "notes_text", "notes_fts", "note_fields")

#: Accent-insensitive tokenization, so that ``decisao`` finds ``decisão``.
_FTS_SCHEMA = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5("
    "relative_path UNINDEXED, title, aliases, body, "
    "tokenize='unicode61 remove_diacritics 2')"
)


@dataclass(frozen=True)
class NoteMeta:
    """What the index knows about a note without reading its file."""

    id: str
    relative_path: str
    type: str
    title: str


@dataclass(frozen=True)
class RefreshStats:
    """Outcome of a refresh."""

    indexed: int
    removed: int


def tokens_of(query: str) -> list[str]:
    """Split a query into the words searched for, lowercase and without repeats."""
    seen: dict[str, None] = {}
    for token in _TOKEN_RE.findall(query.casefold()):
        if token not in seen:
            seen[token] = None
    return list(seen)


class SearchIndex:
    """The registry and full-text index of one base, kept in one SQLite file."""

    def __init__(self, db_path: Path) -> None:
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._prepare_schema()
            self.fts_enabled = self._enable_full_text()
            self._conn.commit()

    def _prepare_schema(self) -> None:
        """Create the tables, rebuilding them first when their version changed."""
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version and version != SCHEMA_VERSION:
            logger.info("The search index changed; rebuilding it from the files.")
            for table in _ALL_TABLES:
                try:
                    self._conn.execute(f"DROP TABLE IF EXISTS {table}")
                except sqlite3.DatabaseError:  # pragma: no cover - a table of no module
                    pass
        self._conn.executescript(_SCHEMA)
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _enable_full_text(self) -> bool:
        """Create the full-text table. Returns whether full-text search is available."""
        try:
            self._conn.execute(_FTS_SCHEMA)
            return True
        except sqlite3.OperationalError:
            logger.warning(
                "This SQLite build has no FTS5; search falls back to substring matching."
            )
            self._conn.rollback()
            return False

    # -- Keeping the index in step with the files --------------------------

    def refresh(self, base: BrainBase) -> RefreshStats:
        """Index the files that changed since the last refresh and forget the removed ones."""
        with self._lock:
            known = {
                row["relative_path"]: (row["mtime_ns"], row["size"])
                for row in self._conn.execute("SELECT relative_path, mtime_ns, size FROM notes")
            }
            seen: set[str] = set()
            indexed = 0
            for entry in base.list_files():
                seen.add(entry.relative_path)
                if known.get(entry.relative_path) == (entry.mtime_ns, entry.size):
                    continue
                try:
                    note = base.load(entry)
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    logger.warning("Could not index %s: %s", entry.relative_path, exc)
                    continue
                self._store(note, entry)
                indexed += 1
            removed = 0
            for relative_path in known.keys() - seen:
                self._forget(relative_path)
                removed += 1
            self._conn.commit()
            return RefreshStats(indexed=indexed, removed=removed)

    def upsert(self, note: Note) -> None:
        """Index one note straight after the service has written it."""
        with self._lock:
            self._store(note, entry_for_path(note))
            self._conn.commit()

    def remove(self, relative_path: str) -> None:
        """Forget one file of the base."""
        with self._lock:
            self._forget(relative_path)
            self._conn.commit()

    def _store(self, note: Note, entry: FileEntry) -> None:
        aliases = "\n".join(note.aliases)
        self._conn.execute(
            """
            INSERT OR REPLACE INTO notes
                (id, relative_path, type, title, aliases, author, mtime_ns, size)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                note.id,
                note.relative_path,
                note.type,
                note.title,
                aliases,
                note.author,
                entry.mtime_ns,
                entry.size,
            ),
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO notes_text (relative_path, title, aliases, body)"
            " VALUES (?, ?, ?, ?)",
            (note.relative_path, note.title, aliases, note.body),
        )
        if self.fts_enabled:
            self._conn.execute(
                "DELETE FROM notes_fts WHERE relative_path = ?", (note.relative_path,)
            )
            self._conn.execute(
                "INSERT INTO notes_fts (relative_path, title, aliases, body) VALUES (?, ?, ?, ?)",
                (note.relative_path, note.title, aliases, note.body),
            )
        self._store_fields(note)

    def _store_fields(self, note: Note) -> None:
        """Make the frontmatter searchable by field, such as every task with a status."""
        self._conn.execute("DELETE FROM note_fields WHERE relative_path = ?", (note.relative_path,))
        for name, value in note.frontmatter.items():
            items = value if isinstance(value, (list, tuple)) else [value]
            for item in items:
                if isinstance(item, (str, int, float, bool)) and str(item) != "":
                    self._conn.execute(
                        "INSERT OR IGNORE INTO note_fields (relative_path, name, value)"
                        " VALUES (?, ?, ?)",
                        (note.relative_path, str(name), str(item)),
                    )

    def _forget(self, relative_path: str) -> None:
        for table in _ALL_TABLES:
            self._conn.execute(f"DELETE FROM {table} WHERE relative_path = ?", (relative_path,))

    # -- Lookups -----------------------------------------------------------

    def with_field(self, note_type: str | None, name: str, values: Sequence[str]) -> list[NoteMeta]:
        """Return the notes whose frontmatter field ``name`` has one of ``values``.

        This answers questions such as "every task that is open" without reading
        a file. A field with several values, such as ``contradicts``, matches on
        each of them.
        """
        if not values:
            return []
        placeholders = ", ".join("?" for _ in values)
        sql = (
            "SELECT n.id, n.relative_path, n.type, n.title FROM notes n"
            " WHERE n.relative_path IN"
            " (SELECT relative_path FROM note_fields"
            f" WHERE name = ? AND value IN ({placeholders}))"
        )
        params: list[Any] = [name, *values]
        if note_type is not None:
            sql += " AND n.type = ?"
            params.append(note_type)
        sql += " ORDER BY n.relative_path"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_meta(row) for row in rows]

    def resolve(self, note_id: str) -> NoteMeta | None:
        """Return the note with the given id, or ``None``.

        When two files share an id, the linter reports it; this lookup returns
        the first one by path.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT id, relative_path, type, title FROM notes WHERE id = ?"
                " ORDER BY relative_path LIMIT 1",
                (note_id,),
            ).fetchone()
        return _meta(row) if row else None

    def find_by_path(self, relative_path: str) -> NoteMeta | None:
        """Return the note stored at ``relative_path``, or ``None``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id, relative_path, type, title FROM notes WHERE relative_path = ?",
                (relative_path,),
            ).fetchone()
        return _meta(row) if row else None

    def known_ids(self) -> frozenset[str]:
        """Return every id that exists in the base."""
        with self._lock:
            rows = self._conn.execute("SELECT DISTINCT id FROM notes").fetchall()
        return frozenset(row["id"] for row in rows)

    def duplicates(self) -> dict[str, list[str]]:
        """Return the ids shared by more than one file, with the files involved."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, relative_path FROM notes ORDER BY relative_path"
            ).fetchall()
        seen: dict[str, list[str]] = {}
        for row in rows:
            seen.setdefault(row["id"], []).append(row["relative_path"])
        return {note_id: paths for note_id, paths in seen.items() if len(paths) > 1}

    def all(self, note_type: str | None = None) -> list[NoteMeta]:
        """Return every note, optionally restricted to one type, in path order."""
        sql = "SELECT id, relative_path, type, title FROM notes"
        params: tuple[Any, ...] = ()
        if note_type is not None:
            sql += " WHERE type = ?"
            params = (note_type,)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY relative_path", params).fetchall()
        return [_meta(row) for row in rows]

    def recent(
        self, note_type: str | None = None, limit: int = 20, field: tuple[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """Return the most recently changed notes. Used when a search has no words."""
        sql = "SELECT n.id, n.relative_path, n.type, n.title FROM notes n WHERE 1=1"
        params: list[Any] = []
        if note_type:
            sql += " AND n.type = ?"
            params.append(note_type)
        clause, values = _field_clause(field)
        sql += clause + " ORDER BY n.mtime_ns DESC LIMIT ?"
        params += [*values, limit]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_hit(row, 0.0, "") for row in rows]

    def with_text(self, text: str) -> list[NoteMeta]:
        """Return the notes whose body may contain ``text``.

        The notes are found with the search index, which splits ``text`` into
        words, so the result can hold false positives. The caller confirms each
        candidate by reading its file.
        """
        tokens = tokens_of(text)
        if not tokens:
            return []
        columns = "n.id, n.relative_path, n.type, n.title"
        if self.fts_enabled:
            expression = " ".join(f'"{token}"' for token in tokens)
            sql = (
                f"SELECT {columns} FROM notes_fts"
                " JOIN notes n ON n.relative_path = notes_fts.relative_path"
                " WHERE notes_fts MATCH ? ORDER BY n.relative_path"
            )
            params: list[Any] = [expression]
        else:
            sql = (
                f"SELECT {columns} FROM notes n"
                " JOIN notes_text t ON t.relative_path = n.relative_path"
                " WHERE t.body LIKE ? ORDER BY n.relative_path"
            )
            params = [f"%{text}%"]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_meta(row) for row in rows]

    def stats(self) -> dict[str, Any]:
        """Return how many notes the base holds, in total and by type."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT type, COUNT(*) AS total FROM notes GROUP BY type ORDER BY type"
            ).fetchall()
        by_type = {row["type"]: row["total"] for row in rows}
        return {"notes": sum(by_type.values()), "by_type": by_type}

    def bodies(self, relative_paths: Sequence[str]) -> dict[str, str]:
        """Return the indexed body of each note, by its relative path."""
        if not relative_paths:
            return {}
        marks = ", ".join("?" for _ in relative_paths)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT relative_path, body FROM notes_text WHERE relative_path IN ({marks})",
                list(relative_paths),
            ).fetchall()
        return {row["relative_path"]: row["body"] for row in rows}

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._conn.close()

    # -- Search ------------------------------------------------------------

    def search(
        self,
        query: str,
        note_type: str | None = None,
        limit: int = 20,
        field: tuple[str, str] | None = None,
        loose: bool = True,
    ) -> list[dict[str, Any]]:
        """Search the base for the words of ``query``.

        A note matches when its title, aliases or body contain the words. With
        full-text search available, notes containing every word come first,
        ranked by relevance; if none does, notes containing any word are
        returned. A note whose id or an alias equals the whole query is always
        returned first. With ``field``, a name and a value, only the notes whose
        frontmatter field of that name has that value are returned.

        With ``loose`` false, only notes holding every word are returned: a
        question in free words matches nearly every note on "the" or "of", and
        that noise is worse than nothing when another ranking is beside it.
        """
        tokens = tokens_of(query)
        if not tokens:
            return self.recent(note_type, limit, field)
        if self.fts_enabled:
            hits = self._search_full_text(tokens, note_type, limit, "AND", field)
            if not hits and len(tokens) > 1 and loose:
                hits = self._search_full_text(tokens, note_type, limit, "OR", field)
        else:
            hits = self._search_substring(tokens, note_type, limit, field)
        return _promote_exact(hits, query)

    def _search_full_text(
        self,
        tokens: list[str],
        note_type: str | None,
        limit: int,
        operator: str,
        field: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        expression = f" {operator} ".join(_term(token) for token in tokens)
        sql = """
            SELECT n.id, n.relative_path, n.type, n.title,
                   bm25(notes_fts, 0.0, 5.0, 4.0, 1.0) AS score,
                   snippet(notes_fts, 3, '>>', '<<', '…', ?) AS snippet
            FROM notes_fts
            JOIN notes n ON n.relative_path = notes_fts.relative_path
            WHERE notes_fts MATCH ?
        """
        params: list[Any] = [_SNIPPET_WIDTH, expression]
        if note_type is not None:
            sql += " AND n.type = ?"
            params.append(note_type)
        clause, values = _field_clause(field)
        sql += clause + " ORDER BY score, n.relative_path LIMIT ?"
        params += [*values, limit]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_hit(row, -float(row["score"]), " ".join(row["snippet"].split())) for row in rows]

    def _search_substring(
        self,
        tokens: list[str],
        note_type: str | None,
        limit: int,
        field: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Search without FTS5: every word must appear as a substring.

        Unlike full-text search, this is case-insensitive only for ASCII letters
        and does not fold accents.
        """
        clauses = " OR ".join(
            ["n.id LIKE ?"] + ["t.title LIKE ?", "t.aliases LIKE ?", "t.body LIKE ?"] * 1
        )
        conditions = " AND ".join(f"({clauses})" for _ in tokens)
        sql = (
            "SELECT n.id, n.relative_path, n.type, n.title, t.body"
            " FROM notes n JOIN notes_text t ON t.relative_path = n.relative_path"
            f" WHERE {conditions}"
        )
        patterns: list[Any] = []
        for token in tokens:
            like = f"%{token}%"
            patterns.extend([like] * 4)
        params: list[Any] = list(patterns)
        if note_type is not None:
            sql += " AND n.type = ?"
            params.append(note_type)
        clause, values = _field_clause(field)
        sql += clause + " ORDER BY n.relative_path LIMIT ?"
        params += [*values, limit]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_hit(row, 0.0, _substring_snippet(row["body"], tokens)) for row in rows]


def _term(token: str) -> str:
    """Return the full-text term for one word: its stem as a prefix, when it has one.

    ``decisões`` is searched as every word that starts with ``decis``, so the
    singular, the plural and the word without accents all match. A word with
    no ending to drop is searched as it is.
    """
    root = stem(token)
    if root != fold(token):
        return f'"{root}"*'
    return f'"{token}"'


def entry_for_path(note: Note) -> FileEntry:
    """Describe the file of ``note`` as it is now on disk."""
    stat = note.path.stat()
    return FileEntry(
        relative_path=note.relative_path,
        path=note.path,
        mtime_ns=stat.st_mtime_ns,
        size=stat.st_size,
    )


def _field_clause(field: tuple[str, str] | None) -> tuple[str, list[Any]]:
    """Return the SQL that keeps only the notes with one frontmatter field value.

    Returns the clause, to add to a query that names the table ``notes`` as
    ``n``, and its parameters. Without a field, both are empty.
    """
    if field is None:
        return "", []
    name, value = field
    return (
        " AND n.relative_path IN"
        " (SELECT relative_path FROM note_fields WHERE name = ? AND value = ?)",
        [name, value],
    )


def _meta(row: sqlite3.Row) -> NoteMeta:
    return NoteMeta(
        id=row["id"],
        relative_path=row["relative_path"],
        type=row["type"],
        title=row["title"],
    )


def _hit(row: sqlite3.Row, score: float, snippet: str) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "path": row["relative_path"],
        "title": row["title"],
        "score": score,
        "snippet": snippet,
    }


def _promote_exact(hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Move the note whose id is exactly ``query`` to the first position."""
    wanted = query.strip().casefold()
    for position, hit in enumerate(hits):
        if hit["id"].casefold() == wanted:
            return [hits[position]] + hits[:position] + hits[position + 1 :]
    return hits


def _substring_snippet(body: str, tokens: list[str]) -> str:
    """Return the part of ``body`` around the first word found."""
    lowered = body.casefold()
    positions = [lowered.find(token) for token in tokens]
    positions = [position for position in positions if position >= 0]
    if not positions:
        return body[: 2 * _SNIPPET_WIDTH].strip()
    start = max(0, min(positions) - _SNIPPET_WIDTH)
    return body[start : start + 4 * _SNIPPET_WIDTH].strip().replace("\n", " ")
