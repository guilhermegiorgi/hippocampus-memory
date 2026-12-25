"""The JSON shapes of the REST API.

Request models validate what comes in and describe it in the generated API
documentation. Response models document what goes out; parts that vary by
note, such as frontmatter values, are left open.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: Maximum size of an entry or of a handoff, in characters.
MAX_ENTRY_CHARACTERS = 8192

#: A frontmatter value: a scalar, or a list of scalars.
FieldValue = str | int | float | bool | list[str | int | float | bool]


class _Model(BaseModel):
    """Base model: unknown fields are refused, so that a typo is reported."""

    model_config = ConfigDict(extra="forbid")


# -- Requests ---------------------------------------------------------------


class EntryRequest(_Model):
    """A dated entry to append to a note or to the daily timeline."""

    target: str = Field(
        description="Id of the note to append to, or 'timeline' for the daily note."
    )
    text: str = Field(
        min_length=1, max_length=MAX_ENTRY_CHARACTERS, description="The entry, in Markdown."
    )
    source: str | None = Field(
        default=None,
        description="Who informed the fact, or how it was checked. Written after the author.",
    )
    day: str | None = Field(
        default=None,
        description="Date of the daily note, YYYY-MM-DD. Only with target 'timeline'."
        " Defaults to today in the base's timezone.",
    )


class NoteWriteRequest(_Model):
    """A whole note to create or to replace."""

    expected_version: str | None = Field(
        default=None,
        description="The version of the note as it was read, when replacing it. A write"
        " over a note that changed since is refused with 409. An empty text means the"
        " note must not exist yet.",
    )
    type: str = Field(description="The note type, which decides the folder.")
    body: str = Field(
        min_length=1, description="The Markdown after the frontmatter. Must start with '# Title'."
    )
    aliases: list[str] = Field(
        default_factory=list, description="Other names by which the note is known."
    )
    fields: dict[str, FieldValue] = Field(
        default_factory=dict,
        description="Extra frontmatter, such as status or verified. The fields id, type,"
        " aliases and author are set by the service.",
    )


class StateRequest(_Model):
    """Where a workstream stands now."""

    state: str = Field(
        min_length=1,
        description="Where the work stands, in a few lines: what a session reads before starting.",
    )
    next: str | None = Field(
        default=None, description="The next action, and who can take it. One line."
    )
    open: str | None = Field(
        default=None, description="What is missing, and on whom it depends. One line."
    )
    source: str | None = Field(
        default=None, description="Who informed it, or how it was checked. Written after the agent."
    )
    repo: str | None = Field(
        default=None,
        description="The project the workstream belongs to, as a path: added to its `repos` when"
        " it is not there.",
    )


class HandoffRequest(_Model):
    """The session handoff."""

    content: str = Field(
        min_length=1, max_length=MAX_ENTRY_CHARACTERS, description="The handoff, in Markdown."
    )


# -- Responses --------------------------------------------------------------


# -- Agents -----------------------------------------------------------------


class AgentDetails(BaseModel):
    """An agent that may use the base. Never with a token or a digest."""

    id: str
    role: str
    source: Literal["configuration", "service"] = Field(
        description="Whether the agent comes from the configuration or was created"
        " through the service."
    )
    created_by: str | None = Field(
        default=None, description="The agent that created it, when it was created."
    )
    created_at: str | None = Field(default=None, description="When it was created.")
    revoked_at: str | None = Field(
        default=None, description="When its token stopped being accepted, if it did."
    )


class AgentCreateRequest(_Model):
    """A new agent to admit."""

    id: str = Field(
        description="Id of the new agent: 2 to 64 lowercase letters, digits or hyphens."
    )
    role: str = Field(
        description='Role of the new agent: "curator" or "collaborator". The owner role is'
        " granted only by the configuration, and a curator may create collaborators only."
    )


class AgentCreatedResponse(_Model):
    """An agent as created, with its token."""

    agent: AgentDetails
    token: str = Field(description="The token of the new agent. It is returned this once only.")


class AgentListResponse(_Model):
    """The agents that may use the base."""

    agents: list[AgentDetails]


class AgentRevokedResponse(_Model):
    """An agent whose token stopped being accepted."""

    agent: AgentDetails


class AttentionItem(BaseModel):
    """Something left behind, and what settles it."""

    kind: str = Field(
        description="state-behind, no-workstream, messages-unread, task-idle or tasks-to-check."
    )
    id: str = Field(description="Id of the note it is about, or the project, or 'inbox'.")
    title: str
    message: str = Field(description="What is behind, and the operation that settles it.")


class AttentionElsewhere(BaseModel):
    """What waits for the same agent in another project."""

    scope: str
    idle_tasks: int = 0
    unread_messages: int = 0
    oldest_unread_at: str | None = None


class Attention(BaseModel):
    """What was left behind, for the agent that asked."""

    items: list[AttentionItem] = Field(description="What to settle in this project.")
    count: int = Field(description="How many there are; `items` stops at ten.")
    elsewhere: list[AttentionElsewhere] = Field(
        description="Counts by other project of the same agent: for the owner to know, not for"
        " this session to settle."
    )


class SearchPassage(BaseModel):
    """The part of a note that answers a search."""

    section: str | None = Field(
        default=None, description="The headings the passage sits under, joined by ' > '."
    )
    text: str = Field(description="The passage: a paragraph or a dated entry, at most ~600 chars.")
    matched: str = Field(
        description="How it was chosen: `words` (it holds the query's words), `meaning` (the"
        " part found by meaning) or `start` (none matched, so the definition)."
    )
    other_sections: list[str] = Field(
        default_factory=list,
        description="Other sections that also hold the query's words: the passage may not be"
        " the whole answer.",
    )


class SearchHit(BaseModel):
    """One note found by a search."""

    id: str
    type: str
    path: str
    title: str
    score: float = Field(description="Relevance. Lower is better; 0 when ranking is unavailable.")
    snippet: str = Field(default="", description="Part of the body around a match.")
    passage: SearchPassage | None = Field(
        default=None,
        description="The passage of the note that answers the query, so the note need not be"
        " read whole.",
    )


class SearchResponse(BaseModel):
    """The hits of a search."""

    query: str
    type: str | None
    persona: str | None = Field(
        default=None, description="The persona the hits were restricted to, if any."
    )
    mode: str | None = Field(
        default=None,
        description='How the hits were found: "hybrid", "meaning", or "words" when'
        " the meaning was expected and the search fell back.",
    )
    fallback: str | None = Field(
        default=None, description="Why a search by meaning fell back to the words."
    )
    notes_embedded: int | None = Field(
        default=None, description="How many notes the search by meaning covers."
    )
    hits: list[SearchHit]


class LinkTarget(BaseModel):
    """A note that another note points to."""

    id: str
    exists: bool = Field(description="False when no note has this id.")
    type: str | None = None
    title: str | None = None
    path: str | None = None


class NoteSummary(BaseModel):
    """A note reduced to what identifies it."""

    id: str
    type: str
    title: str
    path: str


class AgentIdentity(BaseModel):
    """The agent a request was made for."""

    id: str
    role: str


class WorkstreamSummary(NoteSummary):
    """An active workstream, with the tasks it still holds."""

    open_tasks: int = Field(default=0, description="Tasks of the workstream that are not finished.")
    state_date: str | None = Field(
        default=None, description="Date of the current State, or null when it has none."
    )
    changes_since_state: int = Field(
        default=0, description="Entries and task changes made after that State."
    )
    state_behind: bool = Field(
        default=False, description="True when the State no longer says where the work stands."
    )


class TaskSummary(BaseModel):
    """A task with the fields a dashboard reads. The text of the task is read with its id."""

    id: str
    type: Literal["task"] = "task"
    title: str
    path: str
    author: str
    status: str = Field(description="open, doing, blocked, done or dropped.")
    assignee: str | None = Field(
        default=None, description="The agent that is to act on the task next."
    )
    persona: str | None = Field(
        default=None,
        description="The function the task was declared under, if any. Declared by the agent,"
        " not checked: the token remains the identity.",
    )
    workstream: str | None = Field(default=None, description="Id of the workstream, if any.")
    scope: str | None = Field(
        default=None,
        description="The project the task belongs to, if it names one of its own. Left out, it"
        " takes the repos of its workstream.",
    )
    due: str | None = Field(default=None, description="Due date, YYYY-MM-DD.")
    defer_until: str | None = Field(
        default=None,
        description="The day the task comes back into view, YYYY-MM-DD. Until then it is open"
        " but set aside. Removed when the task is finished.",
    )
    opened: str | None = Field(default=None, description="Creation date, YYYY-MM-DD.")
    opened_at: str | None = Field(
        default=None,
        description="Creation moment, 'YYYY-MM-DD HH:MM'. Absent on tasks created before it was"
        " recorded: use opened then.",
    )
    closed: str | None = Field(default=None, description="When the task was finished, if it was.")
    triaged: str | None = Field(
        default=None,
        description="The day the finished task was reviewed for triage, if it was.",
    )
    updated: str | None = Field(default=None, description="Last change, 'YYYY-MM-DD HH:MM'.")


class TaskInList(NoteSummary):
    """A workstream referred to by the tasks of a listing."""

    status: str


class HandoffRecord(BaseModel):
    """A task handed over from one agent to another."""

    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from", description="The agent that handed the task over.")
    to: str = Field(description="The agent that received it.")
    at: str = Field(description="When, as 'YYYY-MM-DD HH:MM'.")
    done: str
    next: str
    blocked: str | None = None


class LinksResponse(BaseModel):
    """The links of a note in both directions."""

    id: str
    outgoing: list[LinkTarget]
    incoming: list[NoteSummary]


class TimelineEntryOut(BaseModel):
    """One timed entry of a daily note."""

    time: str
    end: str | None = None
    text: str
    links: list[str] = Field(description="Ids of the notes the entry points to.")


class TimelineDay(BaseModel):
    """The entries of one day."""

    date: str
    entries: list[TimelineEntryOut]


class TimelineResponse(BaseModel):
    """The entries of a period."""

    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from", description="First day of the period.")
    to: str = Field(description="Last day of the period, inclusive.")
    about: str | None = Field(default=None, description="The note the entries were filtered by.")
    days: list[TimelineDay]
    count: int
    truncated: bool = Field(description="True when more entries exist than were returned.")


class IssueOut(BaseModel):
    """One problem found in content or in a base."""

    code: str
    message: str
    line: int | None = None
    path: str | None = None
    severity: str | None = Field(
        default=None, description='"warning" for a problem that never blocks a write.'
    )


class LintResponse(BaseModel):
    """The result of checking a whole base."""

    notes_checked: int
    issues: list[IssueOut]
    summary: dict[str, int] = Field(description="How many times each issue code occurs.")


class ReviewItem(BaseModel):
    """One claim of the base that waits for review."""

    key: str = Field(description="The id of the item, to resolve it with.")
    kind: str = Field(
        description="`contradiction` (a note declares it contradicts others), `stale-fact` (a"
        " fact never verified or verified over 90 days ago) or `inferred` (a block marked as"
        " inferred, unverified or 'appears to')."
    )
    note: str = Field(description="The id of the note the claim is in.")
    type: str
    title: str
    section: str | None = Field(default=None, description="The headings the claim sits under.")
    text: str = Field(description="The claim, at most 400 characters.")
    hint: str = Field(description="What resolving it means.")


class ReviewResponse(BaseModel):
    """The claims that wait for review."""

    items: list[ReviewItem]
    count: int
    total: int = Field(description="How many items match, before the limit.")
    by_kind: dict[str, int] = Field(description="How many items wait, by kind, unfiltered.")
    truncated: bool


class ReviewResolveRequest(_Model):
    """How one item of the review queue was settled."""

    action: str = Field(
        description="`confirm` (the claim holds), `reject` (it does not) or `dismiss` (it is"
        " not a claim, such as an instruction that says 'inferred')."
    )
    note: str = Field(
        min_length=1, description="Who settled it and how. Written in the entry that resolves it."
    )


class ReviewResolveResponse(_Model):
    """The entry that resolved an item."""

    path: str
    entry: str
    commit: str | None = None
    item: ReviewItem


class WriteNoteResponse(_Model):
    """The note as it was written."""

    note: dict[str, Any]
    commit: str | None = Field(default=None, description="Identifier of the git commit, if any.")
    warnings: list[IssueOut] = Field(
        default_factory=list,
        description="Problems that did not block the write, such as a workstream title"
        " that breaks the title convention.",
    )
    follow_up: list[AttentionItem] = Field(
        default_factory=list,
        description="What the write left behind, such as a State older than the work. Empty when"
        " there is nothing to do.",
    )


class DeleteNoteResponse(_Model):
    """A note as it was deleted."""

    id: str
    type: str
    path: str
    deleted: bool
    reason: str
    commit: str | None = Field(default=None, description="Identifier of the git commit, if any.")


class EntryResponse(_Model):
    """An entry as it was written."""

    path: str
    entry: str
    commit: str | None = None
    author: str | None = Field(
        default=None,
        description="Agent that wrote this entry. Only for the timeline: an entry in a note"
        " carries it in its text.",
    )
    day_author: str | None = Field(
        default=None,
        description="Agent that opened the daily note, which may be another. Only for the"
        " timeline.",
    )
    follow_up: list[AttentionItem] = Field(
        default_factory=list,
        description="What the write left behind, such as a State older than the work. Empty when"
        " there is nothing to do.",
    )


class StateRecord(BaseModel):
    """A State, as it reads in the note."""

    date: str
    time: str | None = None
    text: str
    next: str | None = None
    open: str | None = None


class StateResponse(_Model):
    """The State of a workstream as it was written."""

    workstream: str
    path: str
    state: StateRecord
    replaced: str | None = Field(
        default=None,
        description="The caller's own State of the same day whose place this one took, now a"
        " dated entry at the end of the note.",
    )
    repos: list[str] = Field(description="The projects the workstream declares.")
    commit: str | None = Field(default=None, description="Identifier of the git commit, if any.")
    follow_up: list[AttentionItem] = Field(
        default_factory=list, description="The tasks of the workstream that stopped."
    )


class HandoffResponse(_Model):
    """The handoff as it was written."""

    path: str
    scope: str | None = None
    commit: str | None = None


# -- Recorded procedures -------------------------------------------------------


class RecordedStep(_Model):
    """One step of a flow an agent carried out through a screen."""

    action: Literal["open", "click", "type", "select", "press", "scroll", "wait", "assert"]
    target: str = Field(default="", description="A URL for open; otherwise what is on the screen.")
    value: str = Field(default="", description="What is typed or chosen, or the key to press.")
    variable: str = Field(
        default="",
        description="Name of a variable that stands for a private value. Never the value.",
    )
    expect: str = Field(default="", description="What the screen shows when the step worked.")


class ProcedureRecordRequest(_Model):
    """A flow to record as a procedure."""

    title: str = Field(min_length=1, max_length=300, description="How to do it, in one line.")
    steps: list[RecordedStep] = Field(min_length=1, max_length=30)
    purpose: str = Field(default="", description="What the flow is for and when it applies.")
    stable: bool = Field(
        default=False, description="Also keep a replay script: the flow is stable and repeated."
    )
    aliases: list[str] = Field(default_factory=list)


class ProcedureRecordResponse(_Model):
    """A recorded procedure."""

    note: dict[str, Any]
    commit: str | None = None
    variables: list[str]
    replayable: bool


class ReplayResponse(_Model):
    """The replay script of a procedure. Private values are variables the caller fills in."""

    id: str
    title: str
    path: str
    variables: list[str]
    steps: list[dict[str, str]]


# -- Tasks -------------------------------------------------------------------


class TaskCreateRequest(_Model):
    """A task to create."""

    id: str = Field(description="Id of the task: lowercase letters, digits and hyphens.")
    title: str = Field(min_length=1, max_length=300, description="What must be done, in one line.")
    body: str = Field(default="", description="What the task is, for whom and why, in Markdown.")
    done_when: str | None = Field(
        default=None, description="How one tells that the task is finished."
    )
    workstream: str | None = Field(default=None, description="Id of the workstream, if any.")
    assignee: str | None = Field(
        default=None, description="Id of the agent that is to act on it. Default: nobody."
    )
    persona: str | None = Field(
        default=None,
        description="The function the task is declared under, such as 'marketing'. A short text on"
        " one line, declared by the agent and not checked.",
    )
    due: str | None = Field(default=None, description="Due date, YYYY-MM-DD.")
    defer_until: str | None = Field(
        default=None,
        description="Set the task aside until this day, YYYY-MM-DD: today or later.",
    )
    scope: str | None = Field(
        default=None,
        description="The project the task belongs to, as a path, which wins over everything"
        " else. Left out, the task takes the repos of its workstream, and only when the"
        " workstream declares none does it fall back to the project of your session. It"
        " routes which session is shown the task; it grants nothing.",
    )


class TaskUpdateRequest(_Model):
    """A change to a task. Only the fields given are changed."""

    status: str | None = Field(default=None, description="open, doing, blocked, done or dropped.")
    assignee: str | None = Field(
        default=None,
        description="Id of the agent that is to act on the task next. An empty text assigns it to"
        " nobody.",
    )
    persona: str | None = Field(
        default=None,
        description="The function the task is declared under. An empty text removes it.",
    )
    due: str | None = Field(
        default=None, description="Due date, YYYY-MM-DD. An empty text removes it."
    )
    defer_until: str | None = Field(
        default=None,
        description="Set the task aside until this day, YYYY-MM-DD: today or later. An empty"
        " text removes it. Finishing the task removes it too.",
    )
    triaged: str | None = Field(
        default=None,
        description="Day the finished task was reviewed for triage, YYYY-MM-DD: it silences the"
        " task-triage lint. Only on a task that is done. An empty text removes it.",
    )
    closed: str | None = Field(
        default=None,
        description="Corrects the day a finished task was closed, YYYY-MM-DD. Only the owner or"
        " the curator, only with a note saying why, never before the task was opened or in the"
        " future. Other changes keep the closing day as it is.",
    )
    note: str | None = Field(
        default=None,
        description="Why the task changed, written on the task as a dated entry. Required to mark"
        " a task blocked, done or dropped.",
    )
    scope: str | None = Field(
        default=None,
        description="The project the task belongs to, as a path. It wins over the repos of its"
        " workstream. An empty text removes it, and the task goes back to following its"
        " workstream.",
    )
    workstream: str | None = Field(
        default=None,
        description="Id of the workstream the task belongs to. An empty text takes it out.",
    )


class TaskHandoffRequest(_Model):
    """The handover of a task to another agent."""

    to: str = Field(description="Id of the agent that receives the task.")
    done: str = Field(description="What was done so far.")
    next: str = Field(description="What comes next.")
    blocked: str | None = Field(
        default=None, description="What blocks the task, if something does."
    )


class TaskResponse(_Model):
    """A task as it was written."""

    task: TaskSummary
    commit: str | None = Field(default=None, description="Identifier of the git commit, if any.")
    follow_up: list[AttentionItem] = Field(
        default_factory=list,
        description="What the write left behind, such as a State older than the work. Empty when"
        " there is nothing to do.",
    )


class TaskUpdateResponse(TaskResponse):
    """A task as it was changed."""

    entry: str | None = Field(default=None, description="The dated entry written on the task.")


class TaskHandoffResponse(TaskResponse):
    """A task as it was handed over."""

    handoff: HandoffRecord


class TaskListResponse(_Model):
    """The tasks that match the filters of a listing."""

    tasks: list[TaskSummary]
    count: int
    truncated: bool = Field(description="True when more tasks match than were returned.")
    workstreams: dict[str, TaskInList] = Field(
        description="The workstreams referred to by the returned tasks."
    )
    scope: str | None = Field(
        default=None, description="The project the caller declared, when it declared one."
    )
    other_scopes: list[TaskSummary] | None = Field(
        default=None,
        description="The work of the same agent in another project. It is set apart instead"
        " of dropped: read it if you need to, but it is not yours to take.",
    )


# -- Inbox -------------------------------------------------------------------


class MessageSendRequest(_Model):
    """A direct message to another agent."""

    to: str = Field(description="Id of the agent that receives the message.")
    body: str = Field(
        min_length=1,
        max_length=4000,
        description="The message. Short and to the point: what lasts belongs in a note.",
    )
    scope: str | None = Field(
        default=None,
        description="The project the message is about, as a path, which decides which of the"
        " recipient's sessions is shown it first. Always said on purpose: the project of the"
        " sender is not the project of the reader.",
    )
    session: str | None = Field(
        default=None,
        description="The session of the recipient the message is for, as `GET /v1/presence`"
        " shows it in `key`, when several sessions of that agent work on the same project."
        " Only that session is shown it first. Leave it out to reach every session.",
    )


class MessagesReadRequest(_Model):
    """The messages to mark as read."""

    ids: list[str] | None = Field(
        default=None, description="Ids of the messages. Omit it to mark every unread message."
    )


class MessageRecord(BaseModel):
    """A direct message."""

    id: str
    from_: str = Field(alias="from", description="Id of the agent that sent it.")
    to: str = Field(description="Id of the agent that receives it.")
    body: str
    created_at: str
    read: bool
    read_at: str | None = None
    scope: str | None = Field(
        default=None, description="The project the sender said the message is about, if any."
    )
    session: str | None = Field(
        default=None, description="The session of the recipient the sender addressed, if any."
    )
    from_scope: str | None = Field(
        default=None,
        description="The project the sender's session declared, if any. An answer meant for that"
        " session gives it as its `scope`.",
    )
    from_persona: str | None = Field(
        default=None, description="The persona the sender's session declared, if any."
    )
    from_session: str | None = Field(
        default=None,
        description="The label of the sender's session, if it declared one. An answer meant for"
        " it alone gives it as its `session`.",
    )

    model_config = ConfigDict(populate_by_name=True)


class MessageSentResponse(_Model):
    """A message as it was sent."""

    message: MessageRecord


class InboxResponse(_Model):
    """The messages in the caller's inbox."""

    messages: list[MessageRecord]
    count: int
    unread: int = Field(description="How many messages are unread, whatever the filter.")
    truncated: bool = Field(description="True when more messages match than were returned.")
    scope: str | None = Field(
        default=None, description="The project the caller declared, when it declared one."
    )
    unread_here: int | None = Field(
        default=None, description="How many of the unread messages are about that project."
    )
    other_scopes: list[MessageRecord] | None = Field(
        default=None,
        description="Messages to the same agent about another project. Set apart instead of"
        " dropped: an inbox that swallows a message is worse than one that shows too much.",
    )
    session: str | None = Field(
        default=None, description="The session the caller declared, when it declared one."
    )
    other_sessions: list[MessageRecord] | None = Field(
        default=None,
        description="Messages about this project addressed to another session of the same"
        " agent. Set apart, like `other_scopes`: read them if you need to, never as yours.",
    )


class InboxAgentLine(_Model):
    """How one agent is keeping up with its inbox."""

    agent: str = Field(description="The id of the agent the messages were sent to.")
    unread: int = Field(description="How many messages to it are unread.")
    oldest_unread_at: str | None = Field(
        default=None, description="When the oldest unread message was sent, or none."
    )
    last_read_at: str | None = Field(
        default=None,
        description="When it last marked a message as read, among the messages still kept.",
    )


class AllInboxesResponse(_Model):
    """The inboxes of every agent, as the owner sees them."""

    messages: list[MessageRecord] = Field(description="The messages, oldest first.")
    count: int
    agents: list[InboxAgentLine] = Field(
        description="One line per recipient, the most unread first, whatever the status filter."
    )
    truncated: bool = Field(description="True when more messages match than were returned.")


class MessagesReadResponse(_Model):
    """The messages that were marked as read."""

    marked: list[str]
    unread: int


# -- Documents ---------------------------------------------------------------


class DocumentIngestRequest(_Model):
    """A document to store so that it can be searched by meaning."""

    text: str | None = Field(
        default=None,
        description="The whole document. The service cuts it into chunks at the paragraphs."
        " Give this or chunks, not both.",
    )
    chunks: list[str] | None = Field(
        default=None,
        description="The chunks, when the caller already cut the document, as a PDF reader"
        " or a table does. Give this or text, not both.",
    )
    title: str | None = Field(default=None, description="What the document is called.")
    source: str | None = Field(
        default=None,
        description="Where the document itself lives: a path, an address, a shelf. The raw"
        " file is never stored here.",
    )
    note: str | None = Field(
        default=None,
        description="Id of the note that distils this document, when there is one. It must"
        " be a note that exists.",
    )


class DocumentRecord(_Model):
    """A document that was ingested, without its chunks."""

    document: str
    title: str | None = None
    source: str | None = None
    note: str | None = None
    agent: str = Field(description="Id of the agent that ingested it.")
    provider: str
    model: str
    dimensions: int
    chunks: int
    ingested_at: str


class DocumentIngestedResponse(_Model):
    """The document as it was stored."""

    document: DocumentRecord


class DocumentChunk(_Model):
    """One chunk that answers a query."""

    document: str
    position: int = Field(description="Where the chunk sits in the document, counting from 0.")
    text: str
    title: str | None = None
    source: str | None = None
    note: str | None = None
    score: float = Field(
        description="How close it is to the query, from -1 to 1. Higher is closer."
    )


class DocumentSearchResponse(_Model):
    """The passages that answer a query."""

    query: str
    provider: str
    model: str = Field(
        description="Only chunks embedded by this provider and this model were compared."
    )
    hits: list[DocumentChunk]
    count: int


class DocumentListResponse(_Model):
    """The documents that were ingested."""

    documents: list[DocumentRecord]
    count: int
    total: int = Field(description="How many documents are stored in all.")
    chunks: int = Field(description="How many chunks are stored in all.")


class DocumentForgottenResponse(_Model):
    """The document that was deleted."""

    document: str
    forgotten: bool
    chunks: int = Field(description="How many chunks went with it.")


# -- Backup ------------------------------------------------------------------


class BackupStatus(BaseModel):
    """How the copy of the base in its remote repository stands."""

    state: str = Field(
        description="off, idle, pending, syncing, synced, error or conflict. A conflict means the"
        " remote and the base changed the same lines and only a person can decide."
    )
    remote: str | None = Field(
        default=None, description="Address of the remote, without credentials."
    )
    branch: str | None = Field(
        default=None, description="Branch of the remote that receives the base."
    )
    unpushed: int = Field(description="Commits not yet on the remote.")
    last_commit: str | None = Field(default=None, description="The last commit pushed.")
    last_push_at: str | None = Field(default=None, description="When the last push succeeded.")
    last_error: str | None = Field(
        default=None, description="Why the last attempt failed, if it did."
    )
    attempts: int = Field(description="Attempts made since the service started.")


class ContextResponse(_Model):
    """What to read before working on a task."""

    base: dict[str, Any] = Field(description="Configuration declared in index.md.")
    agent: AgentIdentity | None = Field(
        default=None, description="The agent the context was asked for."
    )
    rules: str = Field(description="The short rules every agent follows, as a loop of six steps.")
    index: str | None = Field(default=None, description="The text of index.md, after its header.")
    handoff: str | None = Field(
        default=None,
        description="The handoff of the session's project, or of the whole base when the"
        " session declares no project.",
    )
    handoff_scope: str | None = Field(
        default=None, description="The project whose handoff `handoff` is, if any."
    )
    handoff_without_project: str | None = Field(
        default=None,
        description="With a project declared, the handoff of the whole base, which may be"
        " another project's.",
    )
    active_workstreams: list[WorkstreamSummary]
    open_tasks: list[TaskSummary] = Field(
        default_factory=list, description="Unfinished tasks assigned to the agent."
    )
    scope: str | None = Field(
        default=None, description="The project the caller declared, when it declared one."
    )
    other_scopes: list[TaskSummary] | None = Field(
        default=None,
        description="The work of the same agent in another project. It is set apart instead"
        " of dropped: read it if you need to, but it is not yours to take.",
    )
    inbox_unread: int = Field(
        default=0,
        description="Direct messages waiting in the agent's inbox: read them with list_inbox.",
    )
    attention: Attention | None = Field(
        default=None,
        description="What was left behind: a State older than the work, tasks that stopped,"
        " messages unread for days. Settle the items before starting.",
    )
    stats: dict[str, Any] = Field(description="Number of notes, in total and by type.")
    task: dict[str, Any] | None = Field(
        default=None,
        description="The task or the workstream named by the request, in full, with the notes it"
        " links to and its unfinished tasks.",
    )
    guide: str | None = Field(
        default=None, description="The full text of AGENTS.md, when it was asked for."
    )


class ProjectContextSource(NoteSummary):
    summary: str


class ProjectContextWorkstream(NoteSummary):
    status: str
    state: StateRecord | None
    state_behind: bool = Field(
        default=False, description="True when the work went on after the State was written."
    )


class ProjectContextTask(NoteSummary):
    status: str
    assignee: str | None
    workstream: str | None
    due: str | None
    defer_until: str | None


class ProjectContextDecision(ProjectContextSource):
    contradicts: list[str]


class ProjectContextResponse(BaseModel):
    project: ProjectContextSource
    workstreams: list[ProjectContextWorkstream]
    open_tasks: list[ProjectContextTask]
    decisions: list[ProjectContextDecision]
    truncated: bool


class ErrorBody(BaseModel):
    """The body of an error."""

    code: str = Field(description="A stable name for the kind of error.")
    message: str
    details: Any = Field(default=None, description="Data that helps fix the problem.")


class ErrorResponse(_Model):
    """An error response."""

    error: ErrorBody


class PresenceSession(_Model):
    """One session an agent says is alive. Declared, never verified."""

    key: str = Field(
        description="A name for the session that stays the same between beats, such as the"
        " id of the window it runs in. It is what tells two sessions of one agent apart.",
    )
    state: str = Field(description="busy or idle.")
    scope: str | None = Field(
        default=None, description="The project the session is working on, as a path."
    )
    persona: str | None = Field(
        default=None, description="The function the session is acting under."
    )
    engine: str | None = Field(
        default=None,
        description="What kind of agent runs the session, as lowercase letters, digits and"
        " hyphens. One program may run sessions of several kinds on a single token, and the"
        " agent of that token does not say which. Capitals are folded, so one engine is never"
        " listed under two spellings. Declared, never verified.",
    )
    task: str | None = Field(
        default=None,
        description="The id of the task it is on, when it is on one. It is kept as text and"
        " never checked against the base.",
    )
    label: str | None = Field(
        default=None,
        description="A short line saying what it is doing. Every agent can read it, so it"
        " never holds a credential.",
    )
    last_activity: str | None = Field(
        default=None,
        description="When the session last did something, as the publisher saw it. For a"
        " reader it is information; what expires a record is the service's own clock.",
    )


class PresencePublishRequest(_Model):
    """The live sessions of the calling agent."""

    sessions: list[PresenceSession] = Field(
        default_factory=list,
        description="One item per session. A key already present is renewed; a session that"
        " stops publishing expires on its own, so none has to be removed by hand.",
    )


class PresenceRecord(PresenceSession):
    """A session as a reader sees it."""

    agent: str = Field(description="The agent that published it, taken from its token.")
    seen_at: str | None = Field(
        default=None, description="When the service received this record, by its own clock."
    )
    expires_at: str | None = Field(
        default=None, description="When it is dropped unless it is renewed first."
    )


class PresenceResponse(_Model):
    """The sessions alive right now."""

    sessions: list[PresenceRecord]
    count: int
    seconds: int = Field(description="How long a record lives without being renewed.")
    now: str = Field(description="The service's clock, so a reader compares against it.")
    scope: str | None = Field(default=None, description="The project asked for, if any.")


class ChangeRecord(_Model):
    """One accepted write, as the feed reports it."""

    id: str = Field(description="Id of what changed: a note id, a task id or a message id.")
    kind: str = Field(
        description="What it is about: `note` for a whole note written or replaced, `entry`"
        " for a dated entry added to one, `task` for a task created or changed, `message`"
        " for a direct message that arrived."
    )
    agent: str = Field(description="The agent that made the change, taken from its token.")
    to: str | None = Field(
        default=None,
        description="The agent it is addressed to: the recipient of a message, the assignee"
        " of a task. Null when it is addressed to no one.",
    )
    task: str | None = Field(
        default=None,
        description="The task the change is about, when there is one. For a dated entry it is"
        " the task the entry landed on, which is the change a reader watching statuses misses.",
    )
    scope: str | None = Field(
        default=None, description="The first project the change names, for a reader that routes."
    )
    scopes: list[str] = Field(
        default_factory=list,
        description="Every project it names: the task's own, or the `repos` of its workstream.",
    )
    persona: str | None = Field(
        default=None, description="The persona it was declared under, when there is one."
    )
    workstream: str | None = Field(
        default=None,
        description="The workstream it belongs to: the workstream itself, or the one a task or"
        " a note declares. Null when it belongs to none. Work that lives in no repository has"
        " no project to route by, and is routed by this instead.",
    )
    session: str | None = Field(
        default=None,
        description="For a message, the session of the recipient it is addressed to, when the"
        " sender named one. Null otherwise.",
    )
    title: str = Field(
        description="A short line saying what the change was. Never the content, and for a"
        " message never its body: the recipient reads that with `list_inbox`."
    )
    created_at: str = Field(description="When the service accepted it, as an ISO timestamp.")


class ChangesResponse(_Model):
    """What changed after a cursor."""

    changes: list[ChangeRecord] = Field(description="Oldest first, in the order accepted.")
    count: int = Field(description="How many are in this answer.")
    next_cursor: str = Field(
        description="Send this back as `since` to continue. It is opaque: it stands for the"
        " last change looked at, not for the last one returned, so a page filtered down to"
        " nothing still moves the reader forward."
    )
    gap: bool = Field(
        description="True when the cursor was older than what is kept, or belonged to a feed"
        " that was lost. Changes were missed, and this answer resumes from the oldest there is."
    )
    scanned: int = Field(
        description="How many changes were looked at to build this answer, before the ones"
        " the caller may not see were dropped."
    )
    scope: str | None = Field(default=None, description="The project asked for, if any.")
