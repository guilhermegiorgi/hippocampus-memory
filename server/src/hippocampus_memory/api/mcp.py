"""The MCP adapter.

The same operations as the REST adapter, exposed as MCP tools so that any agent
that speaks MCP can use the base. An agent calls ``get_context`` first and then
reads, searches, works and records in a loop.

The tools are described the way an agent needs to choose between them: each
description says what the tool does, when to use it, what another tool to use
instead, and what comes back. The server instructions state the loop, so that
an agent on its thousandth call is still following the same few steps as on its
first.

The tools are thin: each one asks :class:`RequestIdentity` for the agent and
calls the service. A refusal by the service becomes a tool error whose message
starts with the error code and lists what to fix.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from ..backup import BackupSync, no_backup
from ..domain.errors import BadRequestError, HippocampusError, PermissionDeniedError
from ..domain.identity import Role
from ..service import BrainService
from ..service.project_context import DEFAULT_PROJECT_CONTEXT_LIMIT
from .identity import RequestIdentity

#: Marks tools that change nothing in the base.
_READ_ONLY = {"readOnlyHint": True}

#: Marks tools that only add to the base, without changing what exists.
_APPEND_ONLY = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False}

#: Marks the tool that can replace a whole note.
_DESTRUCTIVE = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False}

#: Marks a tool that reaches outside the base and can be repeated without harm.
_IDEMPOTENT = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}

INSTRUCTIONS = """\
This server gives access to a Markdown knowledge base: the long-term memory of its owner.
For a project status question, use `get_project_context` for a short answer with note sources.
Work in a loop:
1. Orient. Call `get_context` first, with the task when there is one. It returns the `rules` of
   the base, the tasks assigned to you and the workstream for the task. Follow the `rules`.
   Settle what its `attention` lists before new work, and tell the owner what `elsewhere` counts.
2. Plan. `list_tasks` shows what is open and who holds it. Before work that takes more than one
   step, take a task with `update_task` or create one with `create_task`.
3. Read what you need with `read_note`, `get_links`, `get_timeline` and `find_notes`.
   Search before asking the owner anything.
4. Act. The work itself happens outside this base.
5. Record as you go, not at the end: `append_entry` for a dated fact, `write_note` for a new
   note, `update_task` for the state of the task, and `update_state` whenever where the
   workstream stands changes. Do not wait for the owner to ask or for the session to end. When
   the answer to a write has a `follow_up`, settle it in the same turn.
6. Close the loop. Mark a task `done` only with a note saying what was done. When another agent
   continues a task, hand it over with `handoff_task`. Call `set_handoff` before the session ends.
Documents (a PDF, a dataset, long material) are not notes and never become notes. Ingest one
with `ingest_document` and ask it questions with `search_documents`, which returns the passages
that answer them. What is worth keeping from a document you then write as a note that points at
it. `find_notes` searches the base; `search_documents` searches the documents.
One token may run several sessions at once, one per project. A listing then splits what it
returns: the main list is the work of your project and the work that names none, and
`other_scopes` is the work of the same agent in another project. Read `other_scopes` if you need
to, but never take it as your own, and never answer for the session it belongs to.
Two sessions of one agent on the same project may also declare a session of their own; a message
addressed to another of them then comes in `other_sessions`, which is not yours either.
To reach another agent about something urgent that cannot wait, use `send_message`; read your own
messages with `list_inbox` and `mark_messages_read`. A message is not a note and stays out of the
base: anything that should last goes in a note, an entry or a task.
To admit another agent, call `create_agent`. Its token goes straight to that agent through a
secure channel and never into a note.
A write that breaks a rule is rejected with every problem listed. Fix them all and send it
again. Never send a password, token or key.
"""


def describe_error(exc: HippocampusError) -> str:
    """Return the message of a tool error: the code, the explanation and how to fix it."""
    text = f"{exc.code}: {exc.message}"
    if exc.details is not None:
        text += "\n" + json.dumps(exc.details, indent=2, ensure_ascii=False)
    return text


def build_mcp(
    service: BrainService, identity: RequestIdentity, backup: BackupSync | None = None
) -> FastMCP:
    """Return an MCP server exposing the operations of ``service`` as tools.

    ``backup`` is the sync to the remote repository, when one is configured.

    The agent behind each call comes from ``identity``. The server can be run on
    its own or mounted in a FastAPI application; see
    :mod:`hippocampus_memory.api.app`.
    """
    mcp = FastMCP(name="Hippocampus Memory", instructions=INSTRUCTIONS)

    def perform(operation: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Run a service call as the authenticated agent, turning a refusal into a tool error.

        The agent is asked for first, so that a call without one is refused even
        when no HTTP request carried it.
        """
        try:
            identity.current()
            return operation()
        except HippocampusError as exc:
            raise ToolError(describe_error(exc)) from exc

    @mcp.tool(annotations=_READ_ONLY)
    def get_context(task: str | None = None, include_guide: bool = False) -> dict[str, Any]:
        """Return what to read before working on a task. Call this first.

        Args:
            task: The id of a task or of a workstream, or a few words describing the task.
                The task or the workstream is returned in full, with the notes it links to
                and its unfinished tasks.
            include_guide: True to also return the complete text of the base's guide.

        Returns:
            The base configuration, the short rules, the index, the handoff, the active
            workstreams, the tasks assigned to you and the size of the base. With a task,
            it also comes in full. `attention` holds what was left behind: `items` to settle
            in this project, each with the tool that settles it, and `elsewhere`, a count by
            other project to tell the owner about.
        """
        return perform(
            lambda: service.get_context(
                task, include_guide, identity.current(), scope=identity.scope()
            )
        )

    @mcp.tool(annotations=_READ_ONLY)
    def get_project_context(
        project_id: str, limit: int = DEFAULT_PROJECT_CONTEXT_LIMIT
    ) -> dict[str, Any]:
        """Get a compact snapshot for resuming work on a project or workstream.

        Args:
            project_id: Exact note id of the project or workstream. If uncertain, use find_notes.
            limit: Maximum items returned per list, from 1 to 10.

        Returns:
            Sources for the latest recorded workstream states, unfinished tasks
            and decisions that have no recorded replacement.
        """
        return perform(lambda: service.get_project_context(project_id, limit))

    @mcp.tool(annotations=_READ_ONLY)
    def find_notes(
        query: str,
        note_type: str | None = None,
        limit: int = 20,
        persona: str | None = None,
        meaning: bool | None = None,
    ) -> dict[str, Any]:
        """Search the base, in ids, titles, aliases and bodies, by words and by meaning.

        By default both are searched and merged (`mode` "hybrid"), so a note that uses
        your words and a note that answers your question in other words both come back.
        Ask a question in your own words or give the term the note uses; both work.

        Args:
            query: The words to search for, or the question.
            note_type: Restrict the search to one type, such as "decision" or "workstream".
            limit: The most hits to return.
            persona: Keep only the notes that declare this persona, as an exact match.
            meaning: Leave it out for both. true searches by meaning only; false by words
                only, which is exact and never reaches the embedding service.

        Returns:
            The hits, most relevant first, each with its id, type, title, path, a snippet and
            the `passage` that answers: the paragraph or dated entry, the `section` it sits
            under and the `other_sections` that mention the words too. Read the whole note
            only when the passage is not enough.
            `mode` says how they were found; `fallback` says why the meaning was not used
            when it was expected.
        """
        return perform(lambda: service.find_notes(query, note_type, limit, persona, meaning))

    @mcp.tool(annotations=_READ_ONLY)
    def read_note(note_id: str) -> dict[str, Any]:
        """Read one note by its id.

        Args:
            note_id: The id of the note, which is its file name without ".md".

        Returns:
            The note's frontmatter, body, the ids it links to and its format problems.
        """
        return perform(lambda: service.read_note(note_id))

    @mcp.tool(annotations=_READ_ONLY)
    def get_links(note_id: str) -> dict[str, Any]:
        """List the links of a note in both directions.

        Args:
            note_id: The id of the note.

        Returns:
            `outgoing`: the notes it points to, marking those that do not exist.
            `incoming`: the notes that point to it.
        """
        return perform(lambda: service.get_links(note_id))

    @mcp.tool(annotations=_READ_ONLY)
    def get_graph(
        note_id: str | None = None,
        depth: int = 2,
        types: list[str] | None = None,
        exclude_types: list[str] | None = None,
    ) -> dict[str, Any]:
        """Return the notes of the base and the links between them, as nodes and edges.

        Args:
            note_id: Return only the neighbourhood of this note. Omit it for the whole base.
            depth: How many links away from `note_id`, from 1 to 6. Links count in both directions.
            types: Keep only notes of these types.
            exclude_types: Leave out the notes of these types, such as
                ["timeline-daily", "task"] to count orphans without the daily notes.

        Returns:
            `nodes`, each with id, type, title, path, folder, links_in, links_out and its
            connected `group`, and `edges`, each with `source` and `target`.
        """
        return perform(lambda: service.get_graph(note_id, depth, types, exclude_types))

    @mcp.tool(annotations=_READ_ONLY)
    def graph_metrics(top: int = 15) -> dict[str, Any]:
        """Measure where the memory is weak, for curation.

        Args:
            top: The most entries in each ranked list.

        Returns:
            `orphans` (notes with no links at all), `hubs` (the most linked notes), `clusters`
            by type, folder and tag, connected `groups`, and `broken_links`.
        """
        return perform(lambda: service.graph_metrics(top))

    @mcp.tool(annotations=_READ_ONLY)
    def get_timeline(
        date_from: str | None = None,
        date_to: str | None = None,
        about: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Return what happened in a period, from the daily notes.

        Args:
            date_from: First day, as YYYY-MM-DD. Default: six days before the last day.
            date_to: Last day, as YYYY-MM-DD. Default: today in the base's timezone.
            about: Keep only the entries that link to this note id.
            limit: The most entries to return.

        Returns:
            The days in the period, each with its timed entries, their text and their links.
        """
        return perform(lambda: service.get_timeline(date_from, date_to, about, limit))

    @mcp.tool(annotations=_READ_ONLY)
    def lint() -> dict[str, Any]:
        """Check the whole base against its rules. Nothing is changed.

        Returns:
            Every problem found, in path order, and a count of problems by code.
        """
        return perform(service.lint)

    @mcp.tool(annotations=_READ_ONLY)
    def list_review(
        kind: str | None = None, note_type: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """List the claims of the base that wait for a person to confirm them.

        One item per claim: a block marked `(inferred)`, "appears to" or "unverified"; a fact
        never verified or verified over 90 days ago; a note that declares `contradicts`. Bring
        them to the owner instead of reading them as true. Any role may read the queue.

        Args:
            kind: "contradiction", "stale-fact" or "inferred". Default: all.
            note_type: Keep only the claims in notes of this type.
            limit: Most items to return.

        Returns:
            The items, contradictions first, each with its `key`, the note, the section, the
            text of the claim and what resolving it means; and how many wait by kind.
        """
        return perform(lambda: service.list_review(kind, note_type, limit))

    @mcp.tool(annotations=_APPEND_ONLY)
    def resolve_review(key: str, action: str, note: str) -> dict[str, Any]:
        """Settle one claim of the review queue. Only the owner and the curator may.

        It writes a dated entry in the claim's note, `review:<key> confirmed: «…» — note`, and
        the claim leaves the queue. The claim itself is never rewritten. Confirming a stale fact
        also sets its `verified` to today. A contradiction is settled by a decision of source of
        truth instead, so it is refused here.

        Args:
            key: The `key` of the item, as `list_review` gives it.
            action: "confirm" (it holds), "reject" (it does not) or "dismiss" (it is not a
                claim, such as an instruction that happens to say "inferred").
            note: Who settled it and how, such as the owner's words and the date.

        Returns:
            The entry written, the git commit and the item it settled.
        """
        return perform(lambda: service.resolve_review(identity.current(), key, action, note))

    @mcp.tool(annotations=_APPEND_ONLY)
    def append_entry(
        target: str,
        text: str,
        source: str | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        """Append a dated entry to a note, or to the daily timeline.

        This is the way to add to a note that another agent wrote. Every role may use it.
        The entry carries the time, your agent id and the project of your session, so do not
        repeat them in the text or in `source`.

        Args:
            target: The id of the note to append to, or "timeline" for the daily note.
            text: The entry, in Markdown. Links must point to existing notes.
            source: Who informed the fact, or how it was checked.
            day: The date of the daily note, as YYYY-MM-DD. Only with "timeline".
                Default: today.

        Returns:
            The path of the file written, the entry as written, the git commit, if any, and
            `follow_up`: what is now behind, such as the State of the workstream.
        """
        return perform(lambda: service.append_entry(identity.current(), target, text, source, day))

    @mcp.tool(annotations=_APPEND_ONLY)
    def update_state(
        workstream_id: str,
        state: str,
        next: str | None = None,
        open: str | None = None,
        source: str | None = None,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Say where a workstream stands now. Any agent may, whoever wrote the note.

        Call it during the work, each time where the workstream stands changes: something was
        delivered, decided, blocked or cancelled. The State is what the owner and the next
        session read first, and an entry added with `append_entry` does not change it. The
        States that were there stay in the note as history. Read the current one first and keep
        what still holds: another session may have written it.

        Args:
            workstream_id: The id of the workstream.
            state: Where the work stands, in a few lines of plain text or bullets, up to 1500
                characters. Say the result, not the history.
            next: The next action, and who can take it. One line.
            open: What is missing, and on whom it depends. One line.
            source: Who informed it, or how it was checked.
            repo: The project of the workstream, as a path. It is added to the `repos` of the
                note, so that a session in that project is told when the State falls behind.

        Returns:
            The State as written, `replaced`: your own State of the same day whose place it
            took, now a dated entry of the note, the `repos`, the git commit and `follow_up`:
            the tasks of the workstream that stopped, to update or finish.
        """
        return perform(
            lambda: service.update_state(
                identity.current(), workstream_id, state, next, open, source, repo
            )
        )

    @mcp.tool(annotations=_DESTRUCTIVE)
    def delete_note(note_id: str, reason: str) -> dict[str, Any]:
        """Delete a note. Only the owner may, or the curator at the owner's request.

        Deleting is never the first way out: a note that stopped being true is superseded
        or closed instead. This is for a note that should not be in the base at all, such
        as a test note. A note that other notes link to is refused, with their ids in the
        error details: fix those links first. The index is never deleted. The file stays
        in the git history.

        Args:
            note_id: The id of the note to delete.
            reason: Why it is deleted, and at whose request. It goes in the commit and on
                the feed of changes.

        Returns:
            The id, type and path of the deleted note, the reason and the git commit, if any.
        """
        return perform(lambda: service.delete_note(identity.current(), note_id, reason))

    @mcp.tool(annotations=_DESTRUCTIVE)
    def write_note(
        note_id: str,
        note_type: str,
        body: str,
        aliases: list[str] | None = None,
        fields: dict[str, Any] | None = None,
        expected_version: str | None = None,
    ) -> dict[str, Any]:
        """Create or replace a whole note. The note is stored in the folder of its type.

        Replace a note only if you created it or you are the curator. To add to another
        agent's note, use `append_entry`. To replace a note, read it first and pass its
        `version` as `expected_version`: if another agent changed it meanwhile, the write
        is refused with the current version instead of erasing their change.

        Args:
            note_id: The id of the note: lowercase letters, digits and hyphens.
            note_type: One of the base's types, such as "person", "org", "project", "tool",
                "fact", "decision", "procedure", "preference", "workstream", "case",
                "timeline-daily", "timeline-monthly" or "comms". A task is created with
                `create_task`, not with this tool.
            body: The Markdown of the note, without frontmatter. It must start with a
                level-one heading that is followed by a definition.
            aliases: Other names by which the note is known.
            fields: Extra frontmatter, such as {"status": "active"} for a workstream or
                {"verified": "2026-01-31"} for a fact. A note may declare {"persona": "marketing"},
                the function you are acting under: a short text on one line, which you declare and
                the service does not check. Notes are then found with the `persona` of
                `find_notes`.
            expected_version: The `version` of the note as `read_note` returned it, when
                replacing it. An empty text means the note must not exist yet.

        Returns:
            The note as written, with its new `version`, the git commit, if any, and
            `warnings`: problems that did not block the write, such as a workstream title
            that breaks the title convention (code "workstream-title") or a replacement made
            without `expected_version` (code "unchecked-replace"). On a decision, `follow_up`
            names the unfinished tasks it may change.
        """
        return perform(
            lambda: service.write_note(
                identity.current(),
                note_id,
                note_type,
                body,
                aliases or [],
                identity.fields_with_persona(fields or {}),
                expected_version,
            )
        )

    @mcp.tool(annotations=_DESTRUCTIVE)
    def set_handoff(content: str) -> dict[str, Any]:
        """Write the session handoff: what the next session needs to continue the work.

        Hold in it only what is not yet in a note. Call it before a session ends. The
        handoff belongs to the project your session declared, and replaces only the
        previous handoff of that project; `get_context` gives it back to the next session
        of the same project. Without a project, it is the handoff of the whole base.

        Args:
            content: The handoff, in Markdown. Links must point to existing notes.

        Returns:
            The path written and the git commit, if any.
        """
        return perform(lambda: service.set_handoff(identity.current(), content, identity.scope()))

    @mcp.tool(annotations=_READ_ONLY)
    def list_agents() -> dict[str, Any]:
        """List the agents that may use the base.

        Returns:
            Every agent, from the configuration and from the service, with its role and,
            for those created through the service, who created it and whether it was revoked.
        """
        return perform(service.list_agents)

    @mcp.tool(annotations=_APPEND_ONLY)
    def create_agent(agent_id: str, role: str) -> dict[str, Any]:
        """Admit a new agent and return its token, once.

        You may give the new agent only a role lower than your own: a collaborator
        creates no one, a curator creates collaborators, and the owner also creates
        curators. The owner role is granted only by the configuration. The token is
        returned now and never again. Hand it to the new agent through a secure channel
        and keep it out of every note.

        Args:
            agent_id: Id of the new agent: 2 to 64 lowercase letters, digits or hyphens.
            role: "curator" or "collaborator".

        Returns:
            The new agent's record and its token.
        """
        return perform(lambda: service.create_agent(identity.current(), agent_id, role))

    # -- Inbox ---------------------------------------------------------------------

    @mcp.tool(annotations=_APPEND_ONLY)
    def send_message(
        to: str, body: str, scope: str | None = None, session: str | None = None
    ) -> dict[str, Any]:
        """Send a direct message to another agent, for urgent coordination that cannot wait.

        Use it for one-off coordination: a warning, a request to stop, a question that blocks
        another agent. Do not use it to record knowledge: for that, write a note, append an
        entry or use a task, so that the fact is linked and searchable. A message is not a
        note: it stays out of the graph, the search, the lint and the backup. Never put a
        password, token or key in it.

        Args:
            to: Id of the receiving agent, as `list_agents` shows it.
            body: The message, up to 4000 characters.
            scope: The project the message is about, as a path, when the receiving agent runs
                several sessions at once and only one of them should see it first. Say it on
                purpose: your project is not the reader's.
            session: The session of the receiving agent the message is for, as `get_presence`
                shows it in `key`, when several sessions of that agent work on the same
                project. Only that session sees it first. Leave it out to reach them all.

        Returns:
            The message, with its id and the time it was sent.
        """
        return perform(lambda: service.send_message(identity.current(), to, body, scope, session))

    @mcp.tool(annotations=_IDEMPOTENT)
    def ingest_document(
        document: str,
        text: str | None = None,
        chunks: list[str] | None = None,
        title: str | None = None,
        source: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Store a document so that it can be searched by meaning, with `search_documents`.

        For what is too big or too raw to be a note: a PDF, a dataset, a long report. The
        chunks never become notes, and the raw file is not stored here. What is worth keeping
        from the document you write afterwards as a note that points at it.

        Ingesting a document under an id that already exists replaces what it held, so a
        corrected document is sent again without leaving the old version behind.

        Args:
            document: Id of the document: lowercase letters, digits, dots, hyphens or
                underscores. Reuse it to replace what was ingested.
            text: The whole document. The service cuts it into chunks at the paragraphs.
                Give this or `chunks`, not both.
            chunks: The chunks, when you already cut the document yourself.
            title: What the document is called.
            source: Where the document itself lives: a path, an address, a shelf.
            note: Id of the note that distils it, when there is one.

        Returns:
            The document as stored, with how many chunks it holds and which model read it.
        """
        return perform(
            lambda: service.ingest_document(
                identity.current(),
                document,
                text=text,
                chunks=chunks,
                title=title,
                source=source,
                note=note,
            )
        )

    @mcp.tool(annotations=_READ_ONLY)
    def search_documents(query: str, limit: int = 5, document: str | None = None) -> dict[str, Any]:
        """Ask the ingested documents a question and get the passages that answer it.

        This searches documents, not the base: use `find_notes` for notes. A passage found
        here is not a note and nobody wrote it for the base, so treat it as the document
        speaking. Quote it with its document and record what matters as a note.

        Args:
            query: The question, in words rather than keywords.
            limit: Most passages to return.
            document: Stay inside this one document.

        Returns:
            The passages, closest first, each with its document, its position and its score.
        """
        return perform(lambda: service.search_documents(identity.current(), query, limit, document))

    @mcp.tool(annotations=_READ_ONLY)
    def list_documents(limit: int = 100) -> dict[str, Any]:
        """List the documents that were ingested, the most recent first.

        Args:
            limit: Most documents to return.

        Returns:
            The documents, with how many chunks each holds and which model read it.
        """
        return perform(lambda: service.list_documents(identity.current(), limit))

    @mcp.tool(annotations=_DESTRUCTIVE)
    def forget_document(document: str) -> dict[str, Any]:
        """Delete an ingested document and every chunk of it.

        The agent that ingested it may delete it, and so may the owner and the curator.

        Args:
            document: Id of the document.

        Returns:
            Which document went, and how many chunks with it.
        """
        return perform(lambda: service.forget_document(identity.current(), document))

    @mcp.tool(annotations=_READ_ONLY)
    def list_inbox(status: str = "unread", limit: int = 50) -> dict[str, Any]:
        """Read the messages other agents sent to you. Each agent reads only its own inbox.

        Reading does not mark a message as read: call `mark_messages_read` once you dealt with it.

        Args:
            status: "unread" (default) or "all".
            limit: Most messages to return.

        Returns:
            The messages, oldest first, and how many are unread. `from_scope` and
            `from_session` say which session of the sender wrote: to answer that one, give them
            as the `scope` and `session` of `send_message`. When your connection declares
            a session, `other_sessions` holds the messages addressed to another session of
            yours: read them if you need to, but they are not yours to act on.
        """
        return perform(
            lambda: service.list_inbox(
                identity.current(), status, limit, identity.scope(), identity.session()
            )
        )

    @mcp.tool(annotations=_READ_ONLY)
    def list_changes(
        since: str | None = None, limit: int = 100, scope: str | None = None
    ) -> dict[str, Any]:
        """What the service accepted since you last looked, as one ordered feed.

        Use it to react instead of to poll everything: a note written or replaced, a dated
        entry added, a task created or changed, a message that arrived. Each change is a short
        summary with what is needed to route it — never the content. Read the thing itself with
        the operation that owns it: `read_note`, `list_tasks`, `list_inbox`.

        A change to the base is visible to every agent, because the base is. A message is not
        part of the base: it appears for its recipient only, and not for the agent that sent it.
        Unlike `list_tasks` and `list_inbox`, this is not narrowed by the project of your own
        session: ask for one with `scope`.

        Args:
            since: The `next_cursor` of an earlier answer. It is opaque: send it back as it
                came. Left out, the feed starts at the present rather than at the oldest change
                kept, so a first call does not hand you work that was handled hours ago.
            limit: Most changes to return.
            scope: Only the changes of this project, as a path. A change that names no project
                is kept as well.

        Returns:
            The changes, oldest first, and `next_cursor` to ask again with. `gap` true means
            your cursor was older than what is kept, or belonged to a feed that was lost:
            changes were missed and the answer resumes from the oldest there is.
        """
        return perform(lambda: service.list_changes(identity.current(), since, limit, scope))

    @mcp.tool(annotations=_READ_ONLY)
    def get_presence(scope: str | None = None) -> dict[str, Any]:
        """The sessions of every agent that are working right now.

        Presence says who is at a keyboard this minute; a task says what there is to do. It is
        held in memory only and a session disappears from it shortly after it stops publishing,
        so it is never evidence that work happened — the task is. Publishing is done over REST
        by whatever runs the sessions, not from here.

        Unlike `list_tasks` and `list_inbox`, this is not narrowed by the project of your own
        session: ask for one with `scope`.

        Args:
            scope: Only the sessions of this project, as a path. A session inside a subfolder
                of it counts. Left out, every live session is returned.

        Returns:
            The live sessions, when each was last seen and when it expires, and the service's
            own clock to compare against.
        """
        return perform(lambda: service.list_presence(scope))

    @mcp.tool(annotations=_IDEMPOTENT)
    def mark_messages_read(ids: list[str] | None = None) -> dict[str, Any]:
        """Mark messages of your inbox as read.

        Args:
            ids: Ids of the messages. Omit it to mark every unread message.

        Returns:
            The ids that were marked and how many messages are still unread.
        """
        return perform(
            lambda: service.mark_messages_read(
                identity.current(), ids, identity.scope(), identity.session()
            )
        )

    # -- Recorded procedures -------------------------------------------------------

    @mcp.tool(annotations=_DESTRUCTIVE)
    def record_procedure(
        procedure_id: str,
        title: str,
        steps: list[dict[str, str]],
        purpose: str = "",
        stable: bool = False,
    ) -> dict[str, Any]:
        """Record a flow you carried out through a screen, so that other agents can repeat it.

        Use it after a flow worked, not before. It writes a procedure note: the steps in
        words, and with `stable` also a replay script.

        Args:
            procedure_id: Id of the procedure: lowercase letters, digits and hyphens.
            title: How to do it, in one line.
            steps: What you did, in order. Each step has an `action` (open, click, type,
                select, press, scroll, wait, assert), a `target` (a URL for open, otherwise
                what is on the screen), and a `value` or a `variable` where the action takes
                one. Anything private is a `variable` such as "password", never a value:
                a typed value that looks private is rejected. At most 30 steps.
            purpose: What the flow is for and when it applies.
            stable: Set it only when the flow is repeated and does not change between runs.

        Returns:
            The note, the commit, the variables a replay must fill in and whether it can be
            replayed.
        """
        return perform(
            lambda: service.record_procedure(
                identity.current(), procedure_id, title, steps, purpose=purpose, stable=stable
            )
        )

    @mcp.tool(annotations=_READ_ONLY)
    def get_replay(procedure_id: str) -> dict[str, Any]:
        """Read the replay script of a procedure recorded as stable.

        Run the steps yourself with your own screen tools, in order. Each variable is filled
        in from where the value is kept (your vault), never asked of the base. If a step no
        longer matches the screen, stop, follow the readable steps in `read_note` and record
        the procedure again.

        Args:
            procedure_id: Id of the procedure.

        Returns:
            The steps as data and the list of variables to fill in.
        """
        return perform(lambda: service.get_replay(procedure_id))

    # -- Tasks -------------------------------------------------------------------

    @mcp.tool(annotations=_READ_ONLY)
    def list_tasks(
        status: str | None = None,
        assignee: str | None = None,
        workstream: str | None = None,
        persona: str | None = None,
    ) -> dict[str, Any]:
        """List the tasks of the base with their status and who holds them.

        Call it to see what to work on, or to see what a workstream still has open.
        By default only the tasks that are not finished are returned.

        Args:
            status: One status or several separated by commas: "open", "doing", "blocked",
                "done", "dropped". "all" returns every task.
            assignee: Keep only the tasks assigned to this agent id.
            workstream: Keep only the tasks of this workstream id.
            persona: Keep only the tasks that declare this persona, as an exact match.

        Returns:
            The tasks, most recently changed first, each with its status, assignee, persona,
            workstream and dates, and the workstreams they refer to. Read the text of a task with
            `read_note`.
        """
        return perform(
            lambda: service.list_tasks(
                status, assignee, workstream, persona=persona, scope=identity.scope()
            )
        )

    @mcp.tool(annotations=_APPEND_ONLY)
    def create_task(
        task_id: str,
        title: str,
        body: str = "",
        done_when: str | None = None,
        workstream: str | None = None,
        assignee: str | None = None,
        due: str | None = None,
        persona: str | None = None,
        scope: str | None = None,
        defer_until: str | None = None,
    ) -> dict[str, Any]:
        """Create a task. Every role may create one. The task starts as "open".

        Use it for work that takes more than one step, so that other agents can see it
        and pick it up.

        Args:
            task_id: The id of the task: lowercase letters, digits and hyphens.
            title: What must be done, in one line. It becomes the heading of the note.
            body: What the task is, for whom and why, in Markdown. Links must point to
                existing notes.
            done_when: How one tells that the task is finished.
            workstream: The id of the workstream the task belongs to, when there is one.
            assignee: The id of the agent that is to act on the task. Default: nobody, and
                the first agent to take it claims it.
            due: The due date, as YYYY-MM-DD.
            persona: The function the task is declared under, such as "marketing": a short
                text on one line, which you declare and the service does not check. Tasks
                are then listed with the `persona` of `list_tasks`.
            scope: The project the task belongs to, as a path, which wins over everything
                else. Left out, the task takes the `repos` of its workstream, and only when
                the workstream declares none does it fall back to the project of your session.
            defer_until: Set the task aside until this day, as YYYY-MM-DD: today or later.
                The task stays open, but is not waiting on anyone until then.

        Returns:
            The task as written and the git commit, if any.
        """
        return perform(
            lambda: service.create_task(
                identity.current(),
                task_id,
                title,
                body,
                done_when=done_when,
                workstream=workstream,
                assignee=assignee,
                due=due,
                persona=identity.persona_for(persona),
                scope=scope,
                session_scope=identity.scope(),
                defer_until=defer_until,
            )
        )

    @mcp.tool(annotations=_APPEND_ONLY)
    def update_task(
        task_id: str,
        status: str | None = None,
        assignee: str | None = None,
        due: str | None = None,
        note: str | None = None,
        persona: str | None = None,
        scope: str | None = None,
        defer_until: str | None = None,
        triaged: str | None = None,
        closed: str | None = None,
        workstream: str | None = None,
    ) -> dict[str, Any]:
        """Change the status, assignee, due date, deferral, persona or project of a task,
        or add a note to it.

        Only the agent holding the task, the owner and the curator may change it. Taking a
        task that nobody holds only needs status "doing". Mark a task "blocked", "done" or
        "dropped" only together with a note that says why. Every change is written on the
        task as a dated entry.

        Args:
            task_id: The id of the task.
            status: "open", "doing", "blocked", "done" or "dropped".
            assignee: The id of the agent that is to act on the task next. An empty text
                assigns it to nobody. To hand a task over with an explanation, use
                `handoff_task`.
            due: The due date, as YYYY-MM-DD. An empty text removes it.
            note: Why the task changed. Required to mark a task blocked, done or dropped.
            persona: The function the task is declared under, as a short text on one line.
                An empty text removes it.
            scope: The project the task belongs to, as a path. It wins over the `repos` of
                its workstream, and it is how a task that already exists is addressed to
                one project. An empty text removes it, and the task follows its workstream
                again. Only whoever may change the task may change this; say it on purpose,
                because a task sent to another project leaves the list of the session
                working on it.
            defer_until: Set the task aside until this day, as YYYY-MM-DD: today or later.
                An empty text removes it. Finishing the task removes it too.
            triaged: The day a finished task was reviewed for triage, as YYYY-MM-DD: today
                or earlier, and only on a task that is done. It silences the `task-triage`
                lint until the task is reopened and closed again. An empty text removes it.
            closed: Corrects the day a finished task was closed, as YYYY-MM-DD. Only the
                owner or the curator, only with a note saying why. Other changes, a note or a
                triage included, keep the closing day as it is.
            workstream: The id of the workstream the task belongs to. An empty text takes it
                out. A task with no project of its own follows the `repos` of its workstream.

        Returns:
            The task as written, the dated entry added to it, the git commit, if any, and
            `follow_up`: what is now behind, such as the State of the workstream.
        """
        return perform(
            lambda: service.update_task(
                identity.current(),
                task_id,
                status,
                assignee,
                due,
                note,
                persona=persona,
                scope=scope,
                defer_until=defer_until,
                triaged=triaged,
                closed=closed,
                workstream=workstream,
            )
        )

    @mcp.tool(annotations=_APPEND_ONLY)
    def handoff_task(
        task_id: str, to: str, done: str, next: str, blocked: str | None = None
    ) -> dict[str, Any]:
        """Hand a task over to another agent, saying where the work stands.

        The next agent reads the handoff on the task before continuing. Write in it what was
        done, what comes next and, when there is one, what blocks the task. The task becomes
        "open" in the hands of the other agent. Only the agent holding the task, the owner
        and the curator may hand it over.

        Args:
            task_id: The id of the task.
            to: The id of the agent that receives the task.
            done: What was done so far.
            next: What comes next.
            blocked: What blocks the task, if something does.

        Returns:
            The task as written, the handoff record and the git commit, if any.
        """
        return perform(
            lambda: service.handoff_task(identity.current(), task_id, to, done, next, blocked)
        )

    # -- Backup ------------------------------------------------------------------

    @mcp.tool(annotations=_READ_ONLY)
    def get_backup_status() -> dict[str, Any]:
        """Tell how the copy of the base in its remote repository stands.

        Returns:
            Whether the base is on the remote ("state"), what is still waiting, and why the
            last attempt failed, if it did. A "conflict" needs the owner: the remote and the
            base changed the same lines.
        """
        return perform(backup.status if backup is not None else no_backup)

    @mcp.tool(annotations=_IDEMPOTENT)
    def sync_backup() -> dict[str, Any]:
        """Push the base to its remote repository now and return how the backup stands.

        The base is pushed on its own after each write. Ask for a sync only when the owner
        needs the remote up to date at this moment. Only the owner and the curator may.

        Returns:
            The state of the backup after the attempt.
        """

        def run() -> dict[str, Any]:
            agent = identity.current()
            if backup is None:
                raise BadRequestError(
                    "no backup remote is configured: set HIPPOCAMPUS_BACKUP_REMOTE"
                )
            if agent.role not in (Role.OWNER, Role.CURATOR):
                raise PermissionDeniedError(
                    "only the owner and the curator may ask for a sync of the backup"
                )
            return backup.run_once()

        return perform(run)

    @mcp.tool(annotations=_DESTRUCTIVE)
    def revoke_agent(agent_id: str) -> dict[str, Any]:
        """Stop accepting the token of an agent created through the service.

        You may revoke only a role lower than your own, and never yourself. An agent
        declared in the configuration is removed there instead.

        Args:
            agent_id: Id of the agent to revoke.

        Returns:
            The agent's record, with the time of revocation.
        """
        return perform(lambda: service.revoke_agent(identity.current(), agent_id))

    return mcp
