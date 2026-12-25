"""The REST adapter.

Every operation of the service has one route under ``/v1``. The routes are
thin: they read the arguments, ask :class:`RequestIdentity` for the agent and
call the service. Errors raised by the service become responses with a status
code and a JSON body:

=======  =====================  ==================================================
Status   Error code             Meaning
=======  =====================  ==================================================
400      ``bad_request``        An argument is missing or malformed.
409      ``conflict``           The request conflicts with the current state, such
                                as an agent id that already exists.
401      ``unauthenticated``    The token is missing or unknown.
403      ``permission_denied``  The agent's role does not allow the operation.
404      ``not_found``          No note has the requested id.
422      ``invalid_content``    The write breaks a rule; ``details`` lists how.
500      ``storage_error``      The base or git could not be used.
503      ``embedding_error``    No embedding service is configured, or the one
                                configured refused the call or could not be
                                reached. Only the document routes raise it.
=======  =====================  ==================================================
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .. import __version__
from ..backup import BackupSync, no_backup
from ..domain.errors import (
    AuthenticationError,
    BadRequestError,
    ConflictError,
    EmbeddingError,
    HippocampusError,
    InvalidContentError,
    NotFoundError,
    PermissionDeniedError,
    StorageError,
)
from ..domain.identity import Role
from ..service import BrainService
from ..service.project_context import DEFAULT_PROJECT_CONTEXT_LIMIT, MAX_PROJECT_CONTEXT_LIMIT
from .graph_page import GRAPH_PAGE
from .identity import RequestIdentity
from .schemas import (
    AgentCreatedResponse,
    AgentCreateRequest,
    AgentListResponse,
    AgentRevokedResponse,
    AllInboxesResponse,
    BackupStatus,
    ChangesResponse,
    ContextResponse,
    DeleteNoteResponse,
    DocumentForgottenResponse,
    DocumentIngestedResponse,
    DocumentIngestRequest,
    DocumentListResponse,
    DocumentSearchResponse,
    EntryRequest,
    EntryResponse,
    HandoffRequest,
    HandoffResponse,
    InboxResponse,
    LinksResponse,
    LintResponse,
    MessageSendRequest,
    MessageSentResponse,
    MessagesReadRequest,
    MessagesReadResponse,
    NoteWriteRequest,
    PresencePublishRequest,
    PresenceResponse,
    ProcedureRecordRequest,
    ProcedureRecordResponse,
    ProjectContextResponse,
    ReplayResponse,
    ReviewResolveRequest,
    ReviewResolveResponse,
    ReviewResponse,
    SearchResponse,
    StateRequest,
    StateResponse,
    TaskCreateRequest,
    TaskHandoffRequest,
    TaskHandoffResponse,
    TaskListResponse,
    TaskResponse,
    TaskUpdateRequest,
    TaskUpdateResponse,
    TimelineResponse,
    WriteNoteResponse,
)

#: Path prefix of every operation.
API_PREFIX = "/v1"

_STATUS_FOR: dict[type[HippocampusError], int] = {
    BadRequestError: 400,
    AuthenticationError: 401,
    PermissionDeniedError: 403,
    NotFoundError: 404,
    InvalidContentError: 422,
    ConflictError: 409,
    StorageError: 500,
    EmbeddingError: 503,
}


def register_error_handlers(app: FastAPI) -> None:
    """Turn the service's errors into HTTP responses."""

    @app.exception_handler(HippocampusError)
    async def handle_error(request: Request, exc: HippocampusError) -> JSONResponse:
        status = _STATUS_FOR.get(type(exc), 500)
        return JSONResponse(status_code=status, content=exc.to_dict())


def register_routes(
    app: FastAPI,
    service: BrainService,
    identity: RequestIdentity,
    backup: BackupSync | None = None,
) -> None:
    """Add the routes of every operation to ``app``.

    ``identity`` supplies the agent on whose behalf a request runs, and
    ``backup`` is the sync to the remote repository, when one is configured. The
    handlers are synchronous on purpose: they run in a worker thread, so that
    the event loop keeps serving other requests while files are read or git runs.
    """
    router = APIRouter(prefix=API_PREFIX, tags=["memory"])

    @app.get("/", tags=["service"], summary="Name the service and where to go next.")
    def root() -> dict[str, Any]:
        """Answer without a token. A deployment platform often probes this path to tell
        whether the service is up, so it says the service is here and no more."""
        return {
            "service": "Hippocampus Memory",
            "version": __version__,
            "health": "/health",
            "docs": "/docs",
            "mcp": "/mcp",
        }

    @app.get(
        "/graph",
        tags=["service"],
        summary="Open the graph of the base in a browser.",
        response_class=HTMLResponse,
    )
    def graph_page() -> HTMLResponse:
        """Serve the page without a token: it holds no data. The page asks for a token and
        reads the graph from ``/v1/graph`` with it."""
        return HTMLResponse(
            GRAPH_PAGE,
            headers={
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline';"
                " style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/health", tags=["service"], summary="Tell whether the service is running.")
    def health() -> dict[str, Any]:
        """Answer without a token. It reports the version, how many notes the base holds and
        whether its backup is keeping up."""
        return {
            "status": "ok",
            "version": __version__,
            "notes": service.stats()["notes"],
            "backup": backup.status()["state"] if backup is not None else no_backup()["state"],
        }

    @router.get(
        "/context",
        response_model=ContextResponse,
        summary="Return what to read before working on a task.",
    )
    def get_context(task: str | None = None, include_guide: bool = False) -> dict[str, Any]:
        """Return the configuration, the short rules, the index, the handoff, the active
        workstreams and the open tasks of the caller, and what was left behind in its project.
        With ``task``, the task or the workstream it names comes in full."""
        return service.get_context(
            task, include_guide, agent=identity.current(), scope=identity.scope()
        )

    @router.get(
        "/projects/{project_id}/context",
        response_model=ProjectContextResponse,
        summary="Get a compact snapshot for resuming work on a project.",
    )
    def get_project_context(
        project_id: str,
        limit: int = Query(
            default=DEFAULT_PROJECT_CONTEXT_LIMIT, ge=1, le=MAX_PROJECT_CONTEXT_LIMIT
        ),
    ) -> dict[str, Any]:
        """Look up a project or workstream by exact note id."""
        identity.current()
        return service.get_project_context(project_id, limit)

    @router.get(
        "/notes/search",
        response_model=SearchResponse,
        summary="Search the base by words, or by meaning.",
    )
    def find_notes(
        q: str = Query(min_length=1, description="The words to search for."),
        note_type: str | None = Query(
            default=None, alias="type", description="Restrict to a type."
        ),
        persona: str | None = Query(
            default=None,
            description="Keep only the notes that declare this persona, as an exact match.",
        ),
        limit: int = Query(default=20, ge=1, description="Most hits to return."),
        meaning: bool | None = Query(
            default=None,
            description="Left out: by words and by meaning together, when an embedding"
            " service is configured. true: by meaning only. false: by words only.",
        ),
    ) -> dict[str, Any]:
        """Search ids, titles, aliases and bodies. Hits are ranked by relevance.

        By default the words and the meaning are searched together when an
        embedding service is configured; ``meaning`` picks one of them.
        """
        return service.find_notes(q, note_type, limit, persona, meaning)

    @router.get(
        "/notes/{note_id}",
        response_model=dict[str, Any],
        summary="Read one note.",
    )
    def read_note(note_id: str) -> dict[str, Any]:
        """Return the note's frontmatter, body, links and format problems."""
        return service.read_note(note_id)

    @router.get(
        "/notes/{note_id}/links",
        response_model=LinksResponse,
        summary="List the links of a note in both directions.",
    )
    def get_links(note_id: str) -> dict[str, Any]:
        """Return the notes the note points to and the notes that point to it."""
        return service.get_links(note_id)

    @router.get(
        "/graph",
        response_model=dict[str, Any],
        summary="Return the notes and the links between them, as a graph.",
    )
    def get_graph(
        note: str | None = Query(
            default=None, description="Return only the neighbourhood of this note."
        ),
        depth: int = Query(default=2, description="How many links away, from 1 to 6."),
        note_type: Annotated[
            list[str] | None, Query(alias="type", description="Keep only notes of these types.")
        ] = None,
        exclude_type: Annotated[
            list[str] | None,
            Query(
                description="Leave out the notes of these types, repeated or separated by"
                " commas, such as timeline-daily,task."
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Return nodes and directed edges. Without ``note`` the answer is the whole base. With
        it, the answer is the notes within ``depth`` links of that note, in both directions.
        Only links to notes that exist become edges."""
        excluded = [
            item.strip()
            for value in exclude_type or ()
            for item in value.split(",")
            if item.strip()
        ]
        return service.get_graph(note, depth, note_type, excluded or None)

    @router.get(
        "/graph/metrics",
        response_model=dict[str, Any],
        summary="Measure where the memory is weak: orphans, hubs, clusters, broken links.",
    )
    def graph_metrics(
        top: int = Query(default=15, description="Most entries in each ranked list."),
    ) -> dict[str, Any]:
        """Report the orphan notes, the most linked notes (hubs), how notes cluster by type,
        folder and tag, the connected groups and the links to notes that do not exist."""
        return service.graph_metrics(top)

    @router.get(
        "/timeline",
        response_model=TimelineResponse,
        summary="Return what happened in a period.",
    )
    def get_timeline(
        date_from: str | None = Query(default=None, alias="from", description="YYYY-MM-DD."),
        date_to: str | None = Query(
            default=None, alias="to", description="YYYY-MM-DD. Default: today."
        ),
        about: str | None = Query(
            default=None, description="Keep only entries linking to this note."
        ),
        limit: int = Query(default=100, ge=1, description="Most entries to return."),
    ) -> dict[str, Any]:
        """Return the timed entries of the daily notes between the two dates, inclusive."""
        return service.get_timeline(date_from, date_to, about, limit)

    @router.get(
        "/lint",
        response_model=LintResponse,
        summary="Check the whole base against the rules.",
    )
    def lint() -> dict[str, Any]:
        """Report every problem found, with a count by issue code. Nothing is changed."""
        return service.lint()

    @router.get(
        "/review",
        response_model=ReviewResponse,
        summary="List the claims of the base that wait for review.",
    )
    def list_review(
        kind: str | None = Query(
            default=None, description="contradiction, stale-fact or inferred."
        ),
        note_type: str | None = Query(default=None, alias="type", description="Note type."),
        limit: int = Query(default=50, ge=1, description="Most items to return."),
    ) -> dict[str, Any]:
        """Inferences, facts due for a check and contradictions, one item per claim. Any role
        may read the queue; only the owner and the curator resolve it."""
        return service.list_review(kind, note_type, limit)

    @router.post(
        "/review/{key}",
        response_model=ReviewResolveResponse,
        summary="Confirm, reject or dismiss one claim of the review queue.",
    )
    def resolve_review(key: str, payload: ReviewResolveRequest) -> dict[str, Any]:
        """Write a dated entry in the claim's note saying how it was settled. The claim is never
        rewritten; confirming a fact also sets its `verified` to today. Owner and curator only."""
        return service.resolve_review(identity.current(), key, payload.action, payload.note)

    @router.post(
        "/entries",
        response_model=EntryResponse,
        status_code=201,
        summary="Append a dated entry to a note or to the daily timeline.",
    )
    def append_entry(payload: EntryRequest) -> dict[str, Any]:
        """Add a dated entry, signed with the agent's id. Any role may do this on any note."""
        return service.append_entry(
            identity.current(), payload.target, payload.text, payload.source, payload.day
        )

    @router.post(
        "/workstreams/{workstream_id}/state",
        response_model=StateResponse,
        status_code=201,
        summary="Say where a workstream stands now.",
    )
    def update_state(workstream_id: str, payload: StateRequest) -> dict[str, Any]:
        """Write the current State of a workstream, above the earlier ones. Any role may do
        this on any workstream; the State another agent wrote stays below as history."""
        return service.update_state(
            identity.current(),
            workstream_id,
            payload.state,
            next=payload.next,
            open=payload.open,
            source=payload.source,
            repo=payload.repo,
        )

    @router.put(
        "/notes/{note_id}",
        response_model=WriteNoteResponse,
        summary="Create or replace a whole note.",
    )
    def write_note(note_id: str, payload: NoteWriteRequest) -> dict[str, Any]:
        """Write a note in the folder of its type. Replacing a note another agent created
        requires the curator or the owner."""
        return service.write_note(
            identity.current(),
            note_id,
            payload.type,
            payload.body,
            payload.aliases,
            identity.fields_with_persona(payload.fields),
            payload.expected_version,
        )

    @router.delete(
        "/notes/{note_id}",
        response_model=DeleteNoteResponse,
        summary="Delete a note: the owner, or the curator at the owner's request.",
    )
    def delete_note(
        note_id: str,
        reason: str = Query(description="Why the note is deleted, and at whose request."),
    ) -> dict[str, Any]:
        """Delete a note that should not be in the base, such as a test note. A note other
        notes link to is refused with 409 and their ids; the index is never deleted. The
        file stays in the git history."""
        return service.delete_note(identity.current(), note_id, reason)

    @router.put(
        "/handoff",
        response_model=HandoffResponse,
        summary="Write the session handoff.",
    )
    def set_handoff(payload: HandoffRequest) -> dict[str, Any]:
        """Write what the next session needs to continue the work."""
        return service.set_handoff(identity.current(), payload.content, identity.scope())

    agents = APIRouter(prefix=API_PREFIX, tags=["agents"])

    @agents.get(
        "/agents",
        response_model=AgentListResponse,
        summary="List the agents that may use the base.",
    )
    def list_agents() -> dict[str, Any]:
        """Return the agents from the configuration and those created through the
        service, revoked ones included. No token is ever part of the answer."""
        return service.list_agents()

    @agents.post(
        "/agents",
        response_model=AgentCreatedResponse,
        status_code=201,
        summary="Admit a new agent and return its token once.",
    )
    def create_agent(payload: AgentCreateRequest) -> dict[str, Any]:
        """Create an agent. The token is in the answer and is never shown again.

        An agent may give the new one only a role lower than its own: a collaborator
        may create no one, a curator may create collaborators, and the owner may also
        create curators. The owner role is granted only by the configuration.
        """
        return service.create_agent(identity.current(), payload.id, payload.role)

    @agents.delete(
        "/agents/{agent_id}",
        response_model=AgentRevokedResponse,
        summary="Stop accepting the token of an agent.",
    )
    def revoke_agent(agent_id: str) -> dict[str, Any]:
        """Revoke an agent created through the service. An agent declared in the
        configuration is revoked by removing it from the configuration."""
        return service.revoke_agent(identity.current(), agent_id)

    tasks = APIRouter(prefix=API_PREFIX, tags=["tasks"])

    @tasks.get(
        "/tasks",
        response_model=TaskListResponse,
        summary="List the tasks that match the filters.",
    )
    def list_tasks(
        status: str | None = Query(
            default=None,
            description="One status or several separated by commas. Default: the tasks that are"
            ' not finished. "all" returns every task.',
        ),
        assignee: str | None = Query(default=None, description="Id of an agent."),
        workstream: str | None = Query(default=None, description="Id of a workstream."),
        persona: str | None = Query(
            default=None,
            description="Keep only the tasks that declare this persona, as an exact match.",
        ),
        limit: int = Query(default=500, ge=1, description="The most tasks to return."),
    ) -> dict[str, Any]:
        """Return the tasks with their status, assignee, workstream and dates, most recently
        changed first. This is what a task dashboard reads."""
        return service.list_tasks(
            status, assignee, workstream, limit, persona=persona, scope=identity.scope()
        )

    @tasks.post(
        "/tasks",
        response_model=TaskResponse,
        status_code=201,
        summary="Create a task.",
    )
    def create_task(payload: TaskCreateRequest) -> dict[str, Any]:
        """Create an open task. Every role may create one."""
        return service.create_task(
            identity.current(),
            payload.id,
            payload.title,
            payload.body,
            done_when=payload.done_when,
            workstream=payload.workstream,
            assignee=payload.assignee,
            due=payload.due,
            persona=identity.persona_for(payload.persona),
            scope=payload.scope,
            session_scope=identity.scope(),
            defer_until=payload.defer_until,
        )

    @tasks.patch(
        "/tasks/{task_id}",
        response_model=TaskUpdateResponse,
        summary="Change the status, assignee, due date, persona or project of a task, or add a"
        " note.",
    )
    def update_task(task_id: str, payload: TaskUpdateRequest) -> dict[str, Any]:
        """Change a task. The agent a task is assigned to may change it, and so may the owner
        and the curator. Marking a task blocked, done or dropped requires a note."""
        return service.update_task(
            identity.current(),
            task_id,
            status=payload.status,
            assignee=payload.assignee,
            due=payload.due,
            note=payload.note,
            persona=payload.persona,
            scope=payload.scope,
            defer_until=payload.defer_until,
            triaged=payload.triaged,
            closed=payload.closed,
            workstream=payload.workstream,
        )

    @tasks.post(
        "/tasks/{task_id}/handoff",
        response_model=TaskHandoffResponse,
        status_code=201,
        summary="Hand a task over to another agent.",
    )
    def handoff_task(task_id: str, payload: TaskHandoffRequest) -> dict[str, Any]:
        """Write what was done, what comes next and what blocks the task on the task itself,
        and make the other agent its assignee."""
        return service.handoff_task(
            identity.current(),
            task_id,
            payload.to,
            payload.done,
            payload.next,
            payload.blocked,
        )

    inbox = APIRouter(prefix=API_PREFIX, tags=["inbox"])

    @inbox.post(
        "/inbox",
        response_model=MessageSentResponse,
        status_code=201,
        summary="Send a direct message to another agent.",
    )
    def send_message(payload: MessageSendRequest) -> dict[str, Any]:
        """Leave a message in another agent's inbox. For urgent, one-off coordination only:
        what should last goes in a note. The message is not a note: it stays out of the
        graph, the search, the lint and the backup, and creates no link. Any role may send."""
        return service.send_message(
            identity.current(), payload.to, payload.body, payload.scope, payload.session
        )

    @inbox.get(
        "/inbox",
        response_model=InboxResponse,
        summary="Read your own inbox.",
    )
    def list_inbox(
        status: str = Query(default="unread", description="unread or all."),
        limit: int = Query(default=50, ge=1, description="Most messages to return."),
    ) -> dict[str, Any]:
        """Return the messages sent to the caller, oldest first. Each agent reads only its
        own inbox. Reading does not mark anything: use ``POST /v1/inbox/read``."""
        return service.list_inbox(
            identity.current(), status, limit, identity.scope(), identity.session()
        )

    @inbox.get(
        "/inbox/all",
        response_model=AllInboxesResponse,
        summary="Read the inboxes of every agent (owner only).",
    )
    def list_all_inboxes(
        status: str = Query(default="unread", description="unread or all."),
        limit: int = Query(default=200, ge=1, description="Most messages to return."),
        to: str | None = Query(default=None, description="Only the messages to this agent."),
    ) -> dict[str, Any]:
        """Return the messages waiting in every agent's inbox, oldest first, and one line per
        agent with how many wait and since when. Only the owner may call it. It only reads:
        nothing is marked as read, and the caller's project does not filter the result."""
        return service.list_all_inboxes(identity.current(), status, limit, to)

    @inbox.post(
        "/inbox/read",
        response_model=MessagesReadResponse,
        summary="Mark messages of your inbox as read.",
    )
    def mark_messages_read(payload: MessagesReadRequest) -> dict[str, Any]:
        """Mark the given messages as read, or every unread message when no id is given."""
        return service.mark_messages_read(
            identity.current(), payload.ids, identity.scope(), identity.session()
        )

    changes = APIRouter(prefix=API_PREFIX, tags=["changes"])

    @changes.get(
        "/changes",
        response_model=ChangesResponse,
        summary="What changed since a cursor, in order.",
    )
    def list_changes(
        since: str | None = Query(
            default=None,
            description="The `next_cursor` of an earlier answer. It is opaque: send it back"
            " unchanged. Left out, the feed starts at the present, so a first poll does not"
            " deliver work that was handled hours ago.",
        ),
        limit: int = Query(default=100, ge=1, description="Most changes to return."),
        scope: str | None = Query(
            default=None,
            description="Only the changes of this project, matched as a path. A change that"
            " names no project is kept as well.",
        ),
    ) -> dict[str, Any]:
        """Return the writes the service accepted after ``since``, oldest first, with the
        cursor to ask again with. Each change is a short summary — kind, id, who made it, who
        it is for, which projects it belongs to — never the content, which is read with the
        operation that owns it. Changes to the base are visible to any token; a message appears
        for its recipient alone, and not even for its sender. Unlike the listings of tasks and
        messages this is not narrowed by the project of the caller's own session, because what
        polls it routes for every session of an identity. ``gap`` true means the cursor was
        older than what is kept, or belonged to a feed that was lost: changes were missed, and
        the answer resumes from the oldest there is."""
        return service.list_changes(identity.current(), since, limit, scope)

    presence = APIRouter(prefix=API_PREFIX, tags=["presence"])

    @presence.put(
        "/presence",
        response_model=PresenceResponse,
        summary="Say which of your sessions are alive.",
    )
    def publish_presence(payload: PresencePublishRequest) -> dict[str, Any]:
        """Record or renew the live sessions of the calling agent, and return them. An agent
        publishes its own sessions only: the identity comes from the token, and the body says
        nothing about it. Presence is not part of the base — it is held in memory, written to
        no file, and forgotten when it stops being renewed or when the service restarts. The
        lasting record of work is the task. Any role may publish."""
        return service.publish_presence(
            identity.current(), [item.model_dump() for item in payload.sessions]
        )

    @presence.get(
        "/presence",
        response_model=PresenceResponse,
        summary="The sessions that are alive right now.",
    )
    def list_presence(
        scope: str | None = Query(
            default=None,
            description="Only the sessions of this project, matched as a path. Left out,"
            " every live session is returned.",
        ),
    ) -> dict[str, Any]:
        """Return every session alive right now, of every agent. Unlike the listings of tasks
        and messages, this one is not narrowed by the project of the caller's own session: a
        board has a project like anything else, and narrowing by it would show the board only
        itself. Ask for a project with ``scope``."""
        return service.list_presence(scope)

    documents = APIRouter(prefix=API_PREFIX, tags=["documents"])

    @documents.put(
        "/documents/{document_id}",
        response_model=DocumentIngestedResponse,
        summary="Store a document so that it can be searched by meaning.",
    )
    def ingest_document(document_id: str, payload: DocumentIngestRequest) -> dict[str, Any]:
        """Cut a document into chunks and store the vector of each one. Give ``text`` and the
        service cuts at the paragraphs, or ``chunks`` when you cut it yourself. Ingesting a
        document that is already there replaces what it held. The chunks are not notes: they
        stay out of the base, the graph, the search, the lint and the backup. The raw file is
        not stored; ``source`` says where it lives. Text that looks like a credential is
        refused, since ingesting sends it to the embedding service."""
        return service.ingest_document(
            identity.current(),
            document_id,
            text=payload.text,
            chunks=payload.chunks,
            title=payload.title,
            source=payload.source,
            note=payload.note,
        )

    @documents.get(
        "/documents",
        response_model=DocumentListResponse,
        summary="List the documents that were ingested.",
    )
    def list_documents(
        limit: int = Query(default=100, ge=1, description="Most documents to return."),
    ) -> dict[str, Any]:
        """Return the documents, the most recent first, with how many chunks each one holds."""
        return service.list_documents(identity.current(), limit)

    @documents.get(
        "/documents/search",
        response_model=DocumentSearchResponse,
        summary="Find the passages that answer a question.",
    )
    def search_documents(
        q: str = Query(description="The question, in words."),
        limit: int = Query(default=5, ge=1, description="Most chunks to return."),
        document: str | None = Query(default=None, description="Stay inside this one document."),
    ) -> dict[str, Any]:
        """Return the chunks closest in meaning to the question, the closest first. Only chunks
        embedded by the provider and the model configured now are compared: changing either
        means ingesting the documents again. Use ``find_notes`` for the base itself; this
        searches documents only."""
        return service.search_documents(identity.current(), q, limit, document)

    @documents.delete(
        "/documents/{document_id}",
        response_model=DocumentForgottenResponse,
        summary="Delete a document and its chunks.",
    )
    def forget_document(document_id: str) -> dict[str, Any]:
        """Delete what was ingested under this id. The agent that ingested it may delete it,
        and so may the owner and the curator."""
        return service.forget_document(identity.current(), document_id)

    procedures = APIRouter(prefix=API_PREFIX, tags=["procedures"])

    @procedures.put(
        "/procedures/{procedure_id}",
        response_model=ProcedureRecordResponse,
        summary="Record a flow done through a screen as a procedure.",
    )
    def record_procedure(procedure_id: str, payload: ProcedureRecordRequest) -> dict[str, Any]:
        """Write the steps as a procedure note. With ``stable`` the note also holds a replay
        script. A private value is a variable, never the value; a step that types into a
        private field without one is rejected."""
        return service.record_procedure(
            identity.current(),
            procedure_id,
            payload.title,
            [step.model_dump() for step in payload.steps],
            purpose=payload.purpose,
            stable=payload.stable,
            aliases=payload.aliases,
        )

    @procedures.get(
        "/procedures/{procedure_id}/replay",
        response_model=ReplayResponse,
        summary="Read the replay script of a stable procedure.",
    )
    def get_replay(procedure_id: str) -> dict[str, Any]:
        """Return the steps as data, and the variables the caller must fill in. The service
        runs nothing: the agent replays the steps with its own screen tools."""
        return service.get_replay(procedure_id)

    remote = APIRouter(prefix=API_PREFIX, tags=["backup"])

    @remote.get(
        "/backup",
        response_model=BackupStatus,
        summary="Tell how the copy of the base in its remote repository stands.",
    )
    def get_backup() -> dict[str, Any]:
        """Return whether the base is on the remote, what is still waiting and why the last
        attempt failed, if it did."""
        return backup.status() if backup is not None else no_backup()

    @remote.post(
        "/backup/sync",
        response_model=BackupStatus,
        summary="Push the base to its remote repository now.",
    )
    def sync_backup() -> dict[str, Any]:
        """Sync now, in this request, and return how the backup stands. The owner and the
        curator may ask for it; otherwise the base is pushed on its own after each write."""
        agent = identity.current()
        if backup is None:
            raise BadRequestError(
                "no backup remote is configured: set HIPPOCAMPUS_BACKUP_REMOTE to the address of"
                " the remote repository"
            )
        if agent.role not in (Role.OWNER, Role.CURATOR):
            raise PermissionDeniedError(
                "only the owner and the curator may ask for a sync of the backup"
            )
        return backup.run_once()

    app.include_router(agents)
    app.include_router(tasks)
    app.include_router(inbox)
    app.include_router(changes)
    app.include_router(presence)
    app.include_router(documents)
    app.include_router(procedures)
    app.include_router(remote)
    app.include_router(router)
