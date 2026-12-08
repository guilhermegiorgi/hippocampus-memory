"""The graph of a base: notes as nodes, ``[[id]]`` links as directed edges.

This module is pure. It receives what the notes say about themselves and
returns the graph and the measures a curator uses to see where the memory is
weak, without reading a single file. The service feeds it.

Only links to notes that exist become edges. A link to an id that does not
exist is reported apart, as a broken link, because it is a defect of the base
and not a part of its shape.
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

#: Deepest neighbourhood a subgraph may ask for.
MAX_DEPTH = 6

#: Entries kept in each ranked list of the metrics unless the caller asks for more.
DEFAULT_TOP = 15


@dataclass(frozen=True)
class GraphNote:
    """What the graph needs to know about one note."""

    id: str
    type: str
    title: str
    path: str
    #: Ids the body links to, in order of appearance, as written (they may not exist).
    links: tuple[str, ...] = ()
    #: Free labels declared in the frontmatter (``tags`` or ``domain``), if any.
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def folder(self) -> str:
        """The folder of the file, up to two levels, such as ``knowledge/facts``."""
        parts = self.path.split("/")[:-1]
        return "/".join(parts[:2]) if parts else "."


def _brief(note: GraphNote) -> dict[str, Any]:
    return {"id": note.id, "type": note.type, "title": note.title, "path": note.path}


class Graph:
    """The notes of a base and the links between those that exist."""

    def __init__(self, notes: Iterable[GraphNote]) -> None:
        # When two files share an id, the first one stands, as in the index.
        self.notes: dict[str, GraphNote] = {}
        for note in notes:
            self.notes.setdefault(note.id, note)
        self.out: dict[str, list[str]] = {note_id: [] for note_id in self.notes}
        self.inc: dict[str, list[str]] = {note_id: [] for note_id in self.notes}
        self.broken: list[tuple[str, str]] = []
        for note in self.notes.values():
            for target in note.links:
                if target == note.id:
                    continue
                if target in self.notes:
                    self.out[note.id].append(target)
                    self.inc[target].append(note.id)
                else:
                    self.broken.append((note.id, target))

    # -- Shape ------------------------------------------------------------------

    def degree(self, note_id: str) -> int:
        """The number of distinct notes linked to or from ``note_id``."""
        return len(set(self.out[note_id]) | set(self.inc[note_id]))

    def neighbours(self, note_id: str) -> set[str]:
        """The notes ``note_id`` links to and those that link to it."""
        return set(self.out[note_id]) | set(self.inc[note_id])

    def reach(self, center: str, depth: int) -> dict[str, int]:
        """Return the notes within ``depth`` links of ``center``, with their distance.

        Links count in both directions, so the neighbourhood holds what the
        note points to and what points to it.
        """
        distance = {center: 0}
        queue = deque([center])
        while queue:
            current = queue.popleft()
            if distance[current] >= depth:
                continue
            for other in sorted(self.neighbours(current)):
                if other not in distance:
                    distance[other] = distance[current] + 1
                    queue.append(other)
        return distance

    def components(self) -> list[list[str]]:
        """Return the connected groups of two or more notes, largest first.

        Direction is ignored. A note with no link at all is an orphan, not a group.
        """
        seen: set[str] = set()
        groups: list[list[str]] = []
        for start in self.notes:
            if start in seen or not self.neighbours(start):
                continue
            group: list[str] = []
            queue = deque([start])
            seen.add(start)
            while queue:
                current = queue.popleft()
                group.append(current)
                for other in self.neighbours(current):
                    if other not in seen:
                        seen.add(other)
                        queue.append(other)
            groups.append(sorted(group))
        groups.sort(key=lambda g: (-len(g), g[0]))
        return groups

    # -- Answers ----------------------------------------------------------------

    def to_dict(
        self,
        ids: Mapping[str, int] | None = None,
        note_types: Sequence[str] | None = None,
        exclude_types: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Return nodes and edges, restricted to ``ids`` and to ``note_types`` when given.

        ``exclude_types`` leaves out the notes of those types, and the links to
        and from them, and the groups are counted without them, so that a count
        of orphans can ignore the daily notes.

        ``ids`` maps each kept note to its distance from the center of a
        subgraph. Every node carries its degrees within the answer, so that a
        viewer can size it, and its connected group, numbered from the
        largest (``-1`` for an orphan).
        """
        keep = [
            note_id
            for note_id in self.notes
            if (ids is None or note_id in ids)
            and (not note_types or self.notes[note_id].type in note_types)
            and not (exclude_types and self.notes[note_id].type in exclude_types)
        ]
        kept = set(keep)
        edges = [
            {"source": source, "target": target}
            for source in keep
            for target in self.out[source]
            if target in kept
        ]
        indegree: Counter[str] = Counter(edge["target"] for edge in edges)
        outdegree: Counter[str] = Counter(edge["source"] for edge in edges)
        # Without the excluded notes the groups are those of what is left, so that
        # a note linked only to daily notes counts as an orphan.
        grouped = (
            Graph(note for note in self.notes.values() if note.type not in exclude_types)
            if exclude_types
            else self
        )
        group_of: dict[str, int] = {}
        for number, group in enumerate(grouped.components()):
            for note_id in group:
                group_of[note_id] = number
        nodes: list[dict[str, Any]] = []
        for note_id in keep:
            note = self.notes[note_id]
            node = _brief(note)
            node.update(
                folder=note.folder,
                tags=list(note.tags),
                links_in=indegree[note_id],
                links_out=outdegree[note_id],
                group=group_of.get(note_id, -1),
            )
            if ids is not None:
                node["distance"] = ids[note_id]
            nodes.append(node)
        return {"nodes": nodes, "edges": edges, "count": {"nodes": len(nodes), "edges": len(edges)}}

    def metrics(self, top: int = DEFAULT_TOP) -> dict[str, Any]:
        """Return the measures of curation for the whole base.

        - ``orphans``: notes with no link in either direction.
        - ``hubs``: the notes most linked to, with how many notes link to each.
        - ``clusters``: how notes group by type, by folder and by declared tag,
          with the links inside each group and the links that leave it.
        - ``groups``: the connected groups, largest first.
        - ``broken_links``: links to ids that do not exist.
        """
        top = max(1, top)
        orphans = [_brief(n) for n in self.notes.values() if not self.neighbours(n.id)]
        orphans.sort(key=lambda n: (n["type"], n["id"]))
        ranked = sorted(
            self.notes.values(),
            key=lambda n: (-len(set(self.inc[n.id])), -self.degree(n.id), n.id),
        )
        hubs = [
            {
                **_brief(n),
                "links_in": len(set(self.inc[n.id])),
                "links_out": len(set(self.out[n.id])),
            }
            for n in ranked[:top]
            if self.inc[n.id]
        ]
        groups = self.components()
        broken = [{"from": source, "to": target} for source, target in sorted(self.broken)]
        edge_count = sum(len(targets) for targets in self.out.values())
        return {
            "notes": len(self.notes),
            "links": edge_count,
            "density": round(edge_count / len(self.notes), 2) if self.notes else 0.0,
            "orphans": {"count": len(orphans), "notes": orphans[: max(top, 50)]},
            "hubs": hubs,
            "clusters": {
                "by_type": self._clusters(lambda n: [n.type or "(none)"]),
                "by_folder": self._clusters(lambda n: [n.folder]),
                "by_tag": self._clusters(lambda n: list(n.tags)),
            },
            "groups": {
                "count": len(groups),
                "largest": [{"size": len(g), "sample": g[:5]} for g in groups[:top]],
            },
            "broken_links": {"count": len(broken), "links": broken[: max(top, 50)]},
        }

    def _clusters(self, labels: Any) -> list[dict[str, Any]]:
        members: dict[str, set[str]] = {}
        for note in self.notes.values():
            for label in labels(note):
                members.setdefault(label, set()).add(note.id)
        result: list[dict[str, Any]] = []
        for label, ids in members.items():
            inside = outside = 0
            for source in ids:
                for target in self.out[source]:
                    if target in ids:
                        inside += 1
                    else:
                        outside += 1
            result.append(
                {
                    "label": label,
                    "notes": len(ids),
                    "links_inside": inside,
                    "links_outside": outside,
                    "orphans": sum(1 for i in ids if not self.neighbours(i)),
                }
            )
        result.sort(key=lambda c: (-c["notes"], c["label"]))
        return result
