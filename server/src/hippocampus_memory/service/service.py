"""The operations agents use on a base.

The service is the only place where the rules, the storage and the search
index meet. It knows nothing about HTTP or MCP, so it can be embedded in
another program or driven from a script.

The operations come in three groups, each in a module of its own:

Reading the base (:mod:`~hippocampus_memory.service.memory`)

- :meth:`BrainService.get_context` — what to read first for a task.
- :meth:`BrainService.find_notes` — search by words, optionally by type.
- :meth:`BrainService.read_note` — one note by id.
- :meth:`BrainService.get_links` — the notes a note points to, and those that point to it.
- :meth:`BrainService.get_timeline` — what happened in a period.
- :meth:`BrainService.lint` — every problem in the base.
- :meth:`BrainService.list_review` — the claims of the base that wait for review.
- :meth:`BrainService.resolve_review` — confirm, reject or dismiss one claim.

Writing to the base (:mod:`~hippocampus_memory.service.memory`)

- :meth:`BrainService.append_entry` — add a dated entry to a note or to the day's log.
- :meth:`BrainService.write_note` — create or replace a whole note.
- :meth:`BrainService.update_state` — say where a workstream stands now.
- :meth:`BrainService.delete_note` — delete a note, for the owner or the curator.
- :meth:`BrainService.set_handoff` — write the session handoff.

Project context (:mod:`~hippocampus_memory.service.project_context`)

- :meth:`BrainService.get_project_context` — resume work with a bounded project snapshot.

The graph of links (:mod:`~hippocampus_memory.service.graph`)

- :meth:`BrainService.get_graph` — the notes and links of the base, or around one note.
- :meth:`BrainService.graph_metrics` — orphans, hubs, clusters and broken links.

Tasks (:mod:`~hippocampus_memory.service.tasks`)

- :meth:`BrainService.list_tasks` — the tasks that match a status, an assignee or a workstream.
- :meth:`BrainService.create_task` — create a task.
- :meth:`BrainService.update_task` — change the status, the assignee or the due date of a task.
- :meth:`BrainService.handoff_task` — hand a task over to another agent.

Documents searched by meaning (:mod:`~hippocampus_memory.service.documents`)

- :meth:`BrainService.ingest_document` — cut a document into chunks and store their vectors.
- :meth:`BrainService.search_documents` — the passages that answer a question.
- :meth:`BrainService.list_documents` — what was ingested.
- :meth:`BrainService.forget_document` — delete a document and its chunks.

The inbox (:mod:`~hippocampus_memory.service.inbox`)

- :meth:`BrainService.send_message` — send a direct message to another agent.
- :meth:`BrainService.list_inbox` — read the messages sent to the caller.
- :meth:`BrainService.mark_messages_read` — mark messages of the caller as read.

Recorded procedures (:mod:`~hippocampus_memory.service.recorder`)

- :meth:`BrainService.record_procedure` — turn a flow done through a screen into a procedure.
- :meth:`BrainService.get_replay` — read the replay script of a stable procedure.

What changed since the last look (:mod:`~hippocampus_memory.service.changes`)

- :meth:`BrainService.list_changes` — the accepted writes after a cursor, in order.

Which sessions are running (:mod:`~hippocampus_memory.service.presence`)

- :meth:`BrainService.publish_presence` — say which sessions of the caller are alive.
- :meth:`BrainService.list_presence` — the sessions alive right now.

Agents (:mod:`~hippocampus_memory.service.agents`)

- :meth:`BrainService.create_agent` — admit a new agent and return its token once.
- :meth:`BrainService.list_agents` — list the agents that may use the base.
- :meth:`BrainService.revoke_agent` — stop accepting the token of an agent.
"""

from __future__ import annotations

from .agents import AgentOperations
from .changes import ChangesOperations
from .documents import DocumentOperations
from .graph import GraphOperations
from .meaning import MeaningOperations
from .presence import PresenceOperations
from .project_context import ProjectContextOperations
from .recorder import RecorderOperations
from .review import ReviewOperations
from .state import StateOperations

__all__ = ["BrainService"]


class BrainService(
    MeaningOperations,
    AgentOperations,
    GraphOperations,
    ProjectContextOperations,
    DocumentOperations,
    RecorderOperations,
    PresenceOperations,
    ChangesOperations,
    ReviewOperations,
    StateOperations,
):
    """Every operation of a base, independent of transport."""
