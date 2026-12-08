"""The operations on the graph of links between notes.

They only read. The graph is built from the notes on disk at the moment of the
call, so it always shows the base as it is, including notes edited outside the
service.
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import BadRequestError
from ..domain.graph import DEFAULT_TOP, MAX_DEPTH, Graph, GraphNote
from .memory import MemoryOperations


def _tags_of(frontmatter: dict[str, Any]) -> tuple[str, ...]:
    """Read the labels a note declares in ``tags`` or ``domain``."""
    labels: list[str] = []
    for key in ("domain", "tags"):
        value = frontmatter.get(key)
        if isinstance(value, str):
            labels.append(value)
        elif isinstance(value, (list, tuple)):
            labels.extend(str(item) for item in value if item is not None)
    return tuple(dict.fromkeys(label.strip() for label in labels if label.strip()))


class GraphOperations(MemoryOperations):
    """Reading the base as a graph."""

    def _graph(self) -> Graph:
        """Build the graph of the whole base. Call inside the lock."""
        notes: list[GraphNote] = []
        for meta in self.index.all():
            note = self.base.load(meta.relative_path)
            notes.append(
                GraphNote(
                    id=note.id,
                    type=note.type,
                    title=note.title,
                    path=note.relative_path,
                    links=tuple(note.links()),
                    tags=_tags_of(note.frontmatter),
                )
            )
        return Graph(notes)

    def get_graph(
        self,
        note_id: str | None = None,
        depth: int = 2,
        types: list[str] | None = None,
        exclude_types: list[str] | None = None,
    ) -> dict[str, Any]:
        """Return the notes and the links between them.

        Without ``note_id`` the answer is the whole base. With it, the answer
        is the neighbourhood of that note: the notes within ``depth`` links,
        following links in both directions, each with its ``distance``.
        ``types`` keeps only notes of those types, and ``exclude_types`` leaves
        out the notes of those types. Every node carries how many
        links enter and leave it within the answer.
        """
        if depth < 1 or depth > MAX_DEPTH:
            raise BadRequestError(f"depth must be between 1 and {MAX_DEPTH}")
        with self._lock:
            self._sync()
            for note_type in (*(types or ()), *(exclude_types or ())):
                self._check_type(note_type)
            graph = self._graph()
            reach = None
            if note_id is not None:
                self._load(note_id)  # a clear 404 when the note does not exist
                reach = graph.reach(note_id, depth)
            answer = graph.to_dict(reach, types, exclude_types)
            if note_id is not None:
                answer["center"] = note_id
                answer["depth"] = depth
            return answer

    def graph_metrics(self, top: int = DEFAULT_TOP) -> dict[str, Any]:
        """Return the measures a curator reads to see where the memory is weak.

        Orphans, hubs, clusters by type, folder and tag, connected groups and
        broken links, for the whole base. ``top`` bounds each ranked list.
        """
        if top < 1:
            raise BadRequestError("top must be at least 1")
        with self._lock:
            self._sync()
            return self._graph().metrics(top)
