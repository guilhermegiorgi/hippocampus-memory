# Hippocampus Memory — the access service

A base is a folder of Markdown notes that serves as the long-term memory of its
owner. Any agent that can read files can work on it directly, following the
guide in [`AGENTS.md`](../AGENTS.md). This service adds a second way in, for
agents that have no access to the folder: it exposes the same operations over
**REST** and over **MCP**, from one process, and it keeps a copy of the base in
a remote repository such as a private one on GitHub.

```text
  agent with access to the folder  ──▶ files and the guide
                                          │
  agents elsewhere (with a token) ─┬─▶ REST  /v1/...  ─┐
                                   └─▶ MCP   /mcp    ─┤
                                                      ▼
                                     service (memory, tasks, agents)
                                                      │
                                     rules: identity, roles, validation
                                                      │
                    ┌─────────────────────────────────┼─────────────────────┐
                    ▼                                 ▼                     ▼
              Markdown files                     git history          search index
          (the base: source of truth)       (one commit per write)  (derived, rebuildable)
                    │
                    └── pushed on its own ──▶ remote repository (GitHub)
```

## Why a service

- **One write path.** With many agents, two ways of writing at once (files from
  one side, an API from the other) end up overwriting each other. Here every
  write goes through the same door, and writes are serialized.
- **Rules enforced by code.** The guide's rules are checked on every write: the
  `id` must be the file name, links must resolve, the required frontmatter must
  be present, and content that looks like a credential is refused.
- **A trustworthy author.** The author of a note comes from the token that
  carried the request, never from what a model says about itself. Each write
  becomes one git commit under that name.
- **Small reads for any agent.** One call returns what the guide says to read
  first, so an agent does not need to load the whole guide.
- **Tasks every agent and every dashboard can rely on.** A task is a note whose
  status and assignee change only through the service, so they always mean what
  they say. Agents hand tasks to one another on the task itself, and a dashboard
  reads one endpoint.
- **A backup that needs no attention.** The base is pushed to a remote
  repository after each write, and edits made by hand are pushed too.

The files remain the source of truth. The search index can be deleted and
rebuilt at any time, and the base can still be read by hand. The one file that
is not derived from the base is the store of ingested documents, which comes
from outside it: it sits next to the base, not in the cache folder.

## Quick start

Requirements: Python 3.11 or later, and `git` if the base is versioned.

```console
$ pip install -e "./server[dev]"
$ hippocampus init ~/brain              # create the structure of a new base
$ cp AGENTS.md ~/brain/                 # every base carries the guide
$ hippocampus token                     # print a token for an agent
```

Declare the first agents in a file outside the base, for example `~/brain-agents.yml`:

```yaml
- agent: guilherme
  role: owner
  token: <the token printed by hippocampus token>
- agent: atlas
  role: curator
  token: <another token>
```

Fill in `~/brain/index.md`, then start the service:

```console
$ HIPPOCAMPUS_BASE=~/brain HIPPOCAMPUS_AGENTS_FILE=~/brain-agents.yml hippocampus serve
INFO:     Uvicorn running on http://127.0.0.1:8000
```

Read and write over REST:

```console
$ export T=<owner token>
$ curl -s -H "Authorization: Bearer $T" localhost:8000/v1/context | head
$ curl -s -X PUT -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
    localhost:8000/v1/notes/acme \
    -d '{"type": "org", "body": "# Acme\n\nA client.", "aliases": ["Acme Corp"]}'
$ curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
    localhost:8000/v1/entries -d '{"target": "acme", "text": "Called to renew.", "source": "phone"}'
```

Connect an MCP client to `http://127.0.0.1:8000/mcp` with the header
`Authorization: Bearer <token>`. For example, with Claude Code:

```console
$ claude mcp add --transport http hippocampus http://127.0.0.1:8000/mcp \
    --header "Authorization: Bearer <token>"
```

With Codex CLI, point the MCP configuration at an environment variable
that holds your agent token. Set `HIPPOCAMPUS_LOCAL_TOKEN` in the terminal
that launches Codex, then register the server once:

```console
$ codex mcp add hippocampus-local --url http://127.0.0.1:8000/mcp --bearer-token-env-var HIPPOCAMPUS_LOCAL_TOKEN
```

Open `/mcp` in Codex to check the connection. The [beginner guide](../docs/getting-started.md)
shows how to create a personal base and load the token from its local
agent configuration.

The interactive documentation of the REST API is at `/docs`.

### Connecting a hosted MCP client (OAuth)

Some clients, such as Gemini, only add a remote MCP server through OAuth: they cannot send
a header you type. Set `HIPPOCAMPUS_PUBLIC_URL` to the address the client reaches (https,
no path) and the service starts answering OAuth next to the bearer tokens, which keep
working as before. In the client, give only the address of the endpoint, for example
`https://memory.example.com/mcp`. The client then does the rest:

1. It gets a `401` that points to `/.well-known/oauth-protected-resource` (RFC 9728), and
   from there to `/.well-known/oauth-authorization-server` (RFC 8414).
2. It registers itself at `/oauth/register` (RFC 7591).
3. It opens `/oauth/authorize` in your browser, with PKCE (S256 only) and the `resource`
   parameter (RFC 8707). The page asks for **the token of an agent**. The client receives
   that agent: same id in the notes and in git, same role, never more. Use the token of a
   collaborator to give a client less than yours.
4. It trades the code at `/oauth/token` for an access token (one hour) and a refresh
   token (30 days, replaced at every use; using an old one again ends the whole grant).

Revoking an agent, or removing it from the configuration, ends the OAuth access it
granted at once. So does changing its token, by creating a revoked agent again or in the
configuration: every client that was approved with the old token has to connect again.
`POST /oauth/revoke` ends one grant. A client that wants a fixed
`client_id` and `client_secret`, as the custom MCP connector of Gemini Enterprise does,
can call `/oauth/register` itself with `"token_endpoint_auth_method": "client_secret_post"`
and use what comes back; the redirect address to register is the one that product shows.
The consent page is hosted by the service, so serve it over https and only approve a
connection you started.

## Resume work on a project

In your MCP client, ask **“Where did we leave off on this project? Use Hippocampus
and cite the notes.”** Use `find_notes` to find the project id if you only know
its name. Then call `get_project_context` with that id. A workstream id also
works when you want to focus on one stream of work.

For the example base, use `project_id: "dispatch-console"`. The response links to
the project and its directly linked workstreams, shows their latest dated
`State` excerpts, and lists unfinished tasks from those workstreams, their
repository scopes, and direct task links. A task with an explicit scope is
routed by that scope when the project has repository paths. With no paths,
a project lookup requires a direct task link to include explicitly scoped
work. Looking up a workstream directly still includes its tasks when there
are no repository paths. The decision list uses links from the project and
workstreams and follows recorded
`supersedes` references to current decisions. Declared contradictions remain
visible for review.

The default is five rows per list, configurable from one to ten. If
`truncated` is true, inspect the sources for more detail. This operation
reads existing records without generating a summary with a model. Use
`get_context` when you need the base rules or the session handoff.

## The loop an agent follows

The context operation sends every agent the same short rules, written as a loop,
and the MCP server states the same loop in its instructions. An agent that works
for hours, over many sessions, starts every session from these six steps:

1. **Orient.** `get_context` returns the configuration of the base, the rules,
   the session handoff, the active workstreams and the tasks assigned to the
   caller. With a task, the task or the workstream it names comes in full.
   What was left behind comes in `attention`, and is settled first.
2. **Plan.** `list_tasks` shows what is open and who holds it. Before work that
   takes more than one step, the agent takes a task or creates one.
3. **Read** what is needed with `read_note`, `get_links`, `get_timeline` and
   `find_notes`, searching before asking the owner anything.
4. **Act.** The work itself happens outside the base.
5. **Record as things happen**, not at the end: a dated entry for each fact, a
   note for each new decision, preference or procedure, the task for its own
   state, and `update_state` each time where the workstream stands changes. When
   the answer to a write has a `follow_up`, it is settled in the same turn.
6. **Close the loop.** A task is marked done only with a note saying what was
   done. When another agent continues it, it is handed over with what was done,
   what comes next and what blocks it. The session handoff is written before
   the session ends. A session that declares its project (the
   `X-Hippocampus-Scope` header) writes and reads the handoff of that project,
   in `handoffs/`, so sessions of different projects never erase each other's;
   one without a project uses `handoff.md`.

A write that breaks a rule is rejected with every problem listed, so that it can
be fixed in one go.

## Keeping the State current

A workstream says where it stands in a dated block, `**State (2026-01-31):**`.
Entries and tasks grow one write at a time, but the State moves only when
somebody rewrites it. A base can be full of fresh entries and still read as
abandoned, because what people read is the State. Three things keep it moving:

- **Any agent may write it.** `update_state` puts a new block above the earlier
  ones, signed and dated, with the next action and what is open. It works on a
  note another agent created, and never rewrites a State another agent wrote.
  When the same agent updates it again on the same day, the new block takes the
  place of its earlier one, which becomes a dated entry of the note. With `repo`, the project is added to
  the `repos` of the workstream, so its sessions are told when the State falls
  behind.
- **`get_context` says what was left behind.** `attention.items` lists what to
  settle in the caller's project, at most ten, each with the operation that
  settles it: `state-behind`, `task-idle`, `messages-unread` and
  `no-workstream`. `attention.elsewhere` counts idle tasks and old messages of
  the same agent in other projects, for it to tell the owner: a project no
  session opens has nobody else to say so.
- **Every write answers with a `follow_up`.** `append_entry`, `write_note`,
  `create_task`, `update_task` and `handoff_task` say when the State of the
  workstream they touched is now behind. On a decision, they also name the
  unfinished tasks it may change (`tasks-to-check`).

| Behind when | |
|---|---|
| A State | an entry or a task changed on a later day, or five times since it was written. What the curator adds to the workstream is not counted |
| A task | its due date passed; or `doing` without a change for 3 days; or `open` or `blocked` for 7. One deferred to a later day is left alone |
| A message | unread for 2 days |

`lint` reports the same for the whole base, for the curator: `state-behind` from
three days on, `task-idle`, and `state-blocks` when a workstream keeps more than
five States. Nothing here blocks a write or changes a note by itself.

The service sees what is written in the base, not the commits of a repository:
work that nobody recorded cannot be pointed out from here.

## Configuration

Every setting is an environment variable. [`env.example`](env.example) lists
them all with their defaults: copy it, fill in what you need and give the copy
to Docker with `--env-file`.

| Variable | Default | Meaning |
|---|---|---|
| `HIPPOCAMPUS_BASE` | current folder | Folder of the base to serve. |
| `HIPPOCAMPUS_DATA_DIR` | `.hippocampus` in the base | Folder for derived files, such as the search index. |
| `HIPPOCAMPUS_AGENTS_FILE` | none | JSON or YAML file declaring the agents. |
| `HIPPOCAMPUS_AGENTS` | none | The same declaration, as JSON text. It is used when the file of agents does not exist. |
| `HIPPOCAMPUS_AGENTS_STORE` | `agents.json` in the data folder | File holding the agents created through the service. |
| `HIPPOCAMPUS_PUBLIC_URL` | unset | Public address of the service, such as `https://memory.example.com`. Setting it turns on OAuth for hosted MCP clients (see "Connecting a hosted MCP client"). |
| `HIPPOCAMPUS_OAUTH_STORE` | `oauth.json` in the data folder | File holding the OAuth clients and grants, as digests only. |
| `HIPPOCAMPUS_INBOX_STORE` | `inbox.json` in the data folder | File holding the direct messages between agents. Outside the base and the backup. |
| `HIPPOCAMPUS_EMBEDDING_PROVIDER` | `voyage` | Which service turns documents into vectors: `voyage`, or `openai` for OpenAI and everything that copies its request shape. |
| `HIPPOCAMPUS_EMBEDDING_API_KEY` | none | Key of that service. With neither this nor a URL, documents cannot be ingested or searched; the rest of the service works as before. |
| `HIPPOCAMPUS_EMBEDDING_MODEL` | the provider's own | Model that produces the vectors, such as `voyage-4-large` or `text-embedding-3-small`. |
| `HIPPOCAMPUS_EMBEDDING_URL` | the provider's own | The **full address of the endpoint**, such as `http://127.0.0.1:8080/v1/embeddings`, and not the base address of the provider: `https://api.voyageai.com/v1` fails with 404. Leave it out with a known provider. An address on its own turns the feature on, for a server that asks for no key. |
| `HIPPOCAMPUS_VECTORS_STORE` | `vectors.sqlite3` in the data folder | File holding the chunks of documents and their vectors. Outside the base and the backup. |
| `HIPPOCAMPUS_REQUIRE_AUTH` | `true` | `false` turns authentication off, and every request is then treated as made by the owner. For a local, single-user machine only. |
| `HIPPOCAMPUS_GIT` | `auto` | `auto` commits when the base is inside a git repository, `on` requires one, and `off` never commits. |
| `HIPPOCAMPUS_BACKUP_REMOTE` | none | Address of the remote repository that receives a copy of the base. Unset means no backup. |
| `HIPPOCAMPUS_BACKUP_TOKEN` | none | Token used to reach that repository over http or https. |
| `HIPPOCAMPUS_BACKUP_BRANCH` | branch checked out | Branch of the remote that receives the base. |
| `HIPPOCAMPUS_BACKUP_DELAY` | `15` | Seconds to wait after a write before pushing. |
| `HIPPOCAMPUS_BACKUP_RETRY` | `300` | Seconds to wait before trying again after a failed attempt. |
| `HIPPOCAMPUS_HOST` | `127.0.0.1` | Address to listen on. |
| `HIPPOCAMPUS_PORT` | `8000` | Port to listen on. |
| `HIPPOCAMPUS_LOG_LEVEL` | `info` | Log level. |

The service refuses to start when authentication is required and no agent is
declared, so it never comes up in an unintended state. It also refuses a backup
without git, an address of a remote that carries a password, and a base that is
not the root of its own git repository.

### Agents and roles

An agent is an id, a role and a token of at least 16 characters. Tokens are
stored as digests and compared in constant time.

An agent is admitted in one of two ways. The first agents are declared in the
configuration, as above. After that, an agent can admit another one through the
service, which is how a new agent starts working without editing a file or
restarting:

```console
$ curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
    localhost:8000/v1/agents -d '{"id": "support-bot", "role": "collaborator"}'
{"agent": {"id": "support-bot", "role": "collaborator", "source": "service", ...},
 "token": "hc_..."}
```

The token is in that answer once and is never shown again: only its digest is
kept. Hand it to the new agent through a secure channel. Over MCP, the token
passes through the context of the agent that made the call; to keep a token out
of every model, create the agent with the REST call above.

| Action | `owner` | `curator` | `collaborator` |
|---|---|---|---|
| Read, search, lint | yes | yes | yes |
| Create a note or a task | yes | yes | yes |
| Append a dated entry to any note | yes | yes | yes |
| Write the handoff | yes | yes | yes |
| Replace a note created by another agent | yes | yes | no |
| Change the type or the folder of a note | yes | yes | no |
| Close a workstream or a case | yes | yes | no |
| Admit an agent | curators and collaborators | collaborators | no one |
| Revoke an agent | curators and collaborators | collaborators | no one |
| Ask for a sync of the backup | yes | yes | no |

Every note carries a `version`, a digest of its file. To replace a note, pass
the `version` you read as `expected_version`: when another agent wrote the note
since, the write is refused with 409 and the current version, so it is read
again and merged instead of erased. Without `expected_version` the replacement
still happens, with an `unchecked-replace` warning.

A task follows a rule of its own: the agent it is assigned to may change it and
finish it, whoever that agent is, and so may the owner and the curator. A task
assigned to nobody may be changed by anyone, and is finished only by the owner
or the curator.

The roles follow the guide: the owner decides, the curator keeps the base
accurate on the owner's behalf, and a collaborator adds to what another agent
wrote only through a dated entry.

Two rules keep the top role safe. The owner role is never granted through the
service, only by the configuration, which only the person who owns the base can
change. And an agent never creates another one with a role as high as its own.
Since no owner is created through the service, none needs to be revoked through
it: an owner is removed by changing the configuration.

### One token, several personas

An agent that acts in several functions does not need a token for each one. In
every note and every task it writes, it may declare a `persona`: the function it
says it is acting under, such as `marketing`.

- A note declares it in `fields`, as in `{"persona": "marketing"}`. A task takes
  it with `create_task` and changes it with `update_task`, where an empty text
  removes it.
- The persona is free text on one line. The service checks only that shape, and
  never whether the persona exists: the agent declares it, so it proves nothing
  about who wrote. The identity and the permissions stay with the token.
- `find_notes` and `GET /v1/notes/search` keep only the notes of one persona
  with `persona=`, and so does `GET /v1/tasks` for tasks. The match is exact.
- A note or a task without a persona is read and listed as before. Nothing is
  migrated.

A session that always acts under the same function can say so once, for the
whole connection, instead of repeating it in every call:

```
X-Hippocampus-Persona: script
```

- It is the default for what the connection **creates**: `write_note` and
  `create_task` take it when the call names no persona. REST and MCP read the
  same header.
- What the call says always wins, including an empty text, which is how a
  session with a header writes something under no persona at all.
- `update_task` never takes it from the header. A session that only adds a note
  to a task would otherwise relabel a task that is not its own; to change the
  persona of a task, say so in the call. (The project of a task is different:
  it is changed after the fact, and the next section says why.)
- It is declared, never checked, exactly like the field. A header proves
  nothing about who is writing: the token remains the identity.

### One token, several sessions

A token often runs several sessions at once, one per project. They share an
inbox and a list of tasks, and nothing in a message says which of them it is
for, so a session reads work assigned to another and starts it.

A session says which project it is working on:

```
X-Hippocampus-Scope: /srv/acme
```

- **A scope is the path of a project**, and nothing more. The service runs in a
  container, far from the machines these paths belong to: it never resolves a
  scope, never follows it and never checks that it exists. It compares it as
  text, and a session inside a subfolder matches the project it sits in.
- **`list_tasks`, `list_inbox` and `get_context` split what they return.** The
  main list holds the work of that project and the work that names none;
  `other_scopes` holds the rest, which belongs to the same agent in another
  project. It is set apart, never dropped — a listing that silently swallows
  work is worse than no filter at all.
- **A workstream declares its projects in `repos`, and a task inherits them.**
  This is what makes routing work: the agent that assigns a task is often not
  the one that will do it, and may know roles rather than paths. A task may
  name a `scope` of its own, which wins.
- **Three things can say which project a task belongs to, read in this order.**
  What the call states wins. Failing that, the `repos` of its workstream.
  Last, the project of the session that created it — only when the workstream
  declares none. Where an agent is sitting is weak evidence next to what a
  workstream says about itself: letting it win would address the task to
  whoever typed it rather than to whoever the work belongs to.
- **A task that already exists is addressed with `update_task`.** The project
  it inherits is written on its workstream, not on itself, so a task whose
  workstream spans no single project — or spans several — could otherwise
  never be settled. The people who may change the rest of the task may change
  this, and no one else: moving a task to another project is how it is hidden
  from the session holding it, so it is not a wider power than changing the
  assignee. An empty text removes it and the task follows its workstream
  again, because addressing one to the wrong project has to be undoable.
- **A message says its project on purpose**, with `scope` on `send_message`,
  and never takes it from the sender: the project of the sender is not the
  project of the reader. What the sender's connection declared comes apart, in
  `from_scope`, `from_persona` and `from_session`, so that the reader knows
  which session wrote and can answer to it.
- **A git worktree is the project it was made from**, not a project of its own.
  A client that takes the scope from the folder it is in should send the main
  repository, which is the parent of
  `git rev-parse --path-format=absolute --git-common-dir`. Otherwise the work
  of that session is filed under a folder that is soon deleted.
- **`mark_messages_read` with no ids marks only what that session was shown.**
  Otherwise one session would bury, for all the others, messages it never saw.
- **A session that sends no header sees everything, as before.** Nothing is
  migrated, and no existing client changes.
- **It routes, it does not authorize.** The header is chosen by the client, so
  it proves nothing about who is calling. Permissions stay with the token.

#### Two sessions on the same project

Optional, for whoever runs several sessions of the same agent on one project,
which the scope cannot tell apart. A connection may name itself with a short
label of its own choosing — the id of a tab, a terminal, a conversation:

```
X-Hippocampus-Session: tab-1
```

- **`send_message` takes `session`**, the label of the recipient's session. The
  sender finds it in `get_presence`, where it is the session's `key`, so a
  client that publishes presence uses the same label for both.
- **`list_inbox` sets apart what is for another session**: a message about this
  project addressed to another session of the same agent comes in
  `other_sessions`, not in `messages`. A message addressed to no session is for
  every session. A message about another project stays in `other_scopes`,
  whatever its session.
- **`mark_messages_read` with no ids leaves the other sessions' messages
  unread**, for the same reason as with the scope.
- **The feed carries the `session` of a message**, so a poller can route it.
- **Without the header nothing changes**: the connection sees every message, as
  before. Like the scope, it routes and never authorizes, and it is not an
  identity: an agent still cannot write to itself, even to another session.
- Tasks do not record the session holding them. Presence already says, live,
  which session is on which task; a session id written into a note would be
  stale the moment that session closes. The commit of a write keeps it.

### Tasks

A task is a note of type `task`, kept in `workstreams/tasks/`. Its `status` is
`open`, `doing`, `blocked`, `done` or `dropped`, and its `assignee` is the id of
the agent that is to act on it next. The status is in the frontmatter alone: a
task changes status many times, and a file that moved each time would make the
history harder to read.

```markdown
---
id: sign-contract
type: task
status: doing
aliases: []
author: guilherme
assignee: support-bot
workstream: renewal
opened: 2026-12-03
updated: 2026-12-03 14:05
---
# Sign the contract

For [[acme]], after the review of the price.

**Done when:** Acme confirms the signed copy in writing.

- 2026-12-03 14:05 status: open → doing; assignee: nobody → support-bot (support-bot)
- 2026-12-03 15:10 handoff: support-bot → guilherme (support-bot)
  - Done: The draft is written.
  - Next: Review the draft.
  - Blocked: Waiting for the price list.
```

The rules of a task:

- Every role may create one. A new task is `open` and assigned to nobody.
- The agent a task is assigned to may change it, and so may the owner and the
  curator. Taking a task that nobody holds only needs `status="doing"`: it is
  then assigned to the caller.
- A task is marked `blocked`, `done` or `dropped` only together with a note that
  says why. Only its assignee, the owner or the curator may finish it.
- Every change is a dated entry on the task, signed by the agent that made it.
  The task keeps the whole history of who did what with it.
- The status, the assignee, the persona and the dates of a task change only
  through the task operations. `write_note` can replace the text of a task, and
  keeps its state.
- A task can be set aside until a day with `defer_until` (`YYYY-MM-DD`, today
  or later). It stays `open` and keeps its assignee; a dashboard reads the day
  to keep it out of the way until then and bring it back on that day. An empty
  text removes it, and finishing the task removes it too. Like every other
  change, it is a dated entry on the task.
- A task created by the service records `opened_at` (`YYYY-MM-DD HH:MM`) next
  to `opened`, for a dashboard that counts the hours a task has waited. Tasks
  older than that field have only `opened`.
- The assignee is always an agent that may use the base, so a dashboard never
  shows a name that does not exist. The persona is not checked: see
  [One token, several personas](#one-token-several-personas).

`handoff_task` hands a task to another agent. It writes on the task what was
done, what comes next and what blocks it, and makes the other agent the
assignee. The next agent finds the task in its own context, with that handoff.
This is the handover between agents; `set_handoff` remains the handover of a
whole session.

A dashboard reads `GET /v1/tasks`. By default it returns the tasks that are not
finished, most recently changed first, each with its status, assignee, persona,
workstream and dates. Filters:

| Question | Call |
|---|---|
| What is open? | `GET /v1/tasks` |
| What does one agent have to do? | `GET /v1/tasks?assignee=atlas` |
| What does one persona have to do? | `GET /v1/tasks?persona=marketing` |
| What does one workstream still hold? | `GET /v1/tasks?workstream=renewal` |
| What was finished? | `GET /v1/tasks?status=done` |
| Everything, for a history view | `GET /v1/tasks?status=all` |

`GET /v1/context` gives the active workstreams, each with how many unfinished
tasks it holds, and the unfinished tasks assigned to the caller.

### Types the base adds

The guide's types cover most bases. A base that needs another one, such as
`client` or `meeting`, declares it in a file `types.yml` at its root, and the
service accepts notes of that type from then on, without a change in the code:

```yaml
- type: client
  folder: entities/clients
  max_bytes: 2048
- type: meeting
  folder: timeline/meetings
  required: [date]
  references: [project]
```

A type declared there with the name of a type of the guide replaces it, which is
how a base moves a type to another folder. `hippocampus init` writes the file
with a commented example.

## Operations

The operations are the same over REST and over MCP.

| To do this | REST | MCP tool | Who may |
|---|---|---|---|
| Get what to read first | `GET /v1/context?task=` | `get_context` | everyone |
| Resume a project or workstream | `GET /v1/projects/{project_id}/context?limit=5` | `get_project_context` | everyone |
| Search by words or by meaning | `GET /v1/notes/search?q=&persona=&meaning=` | `find_notes` | everyone |
| Read a note | `GET /v1/notes/{id}` | `read_note` | everyone |
| Follow links in both directions | `GET /v1/notes/{id}/links` | `get_links` | everyone |
| See the notes and links as a graph | `GET /v1/graph?note=&depth=&type=` | `get_graph` | everyone |
| Measure orphans, hubs, clusters and broken links | `GET /v1/graph/metrics?top=` | `graph_metrics` | everyone |
| Read a period of the timeline | `GET /v1/timeline` | `get_timeline` | everyone |
| Check the whole base | `GET /v1/lint` | `lint` | everyone |
| List the claims that wait for review | `GET /v1/review?kind=&type=&limit=` | `list_review` | everyone |
| Confirm, reject or dismiss one claim | `POST /v1/review/{key}` | `resolve_review` | owner, curator |
| Append a dated entry | `POST /v1/entries` | `append_entry` | everyone |
| Say where a workstream stands now | `POST /v1/workstreams/{id}/state` | `update_state` | everyone |
| Create or replace a note | `PUT /v1/notes/{id}` | `write_note` | see the roles table |
| Write the session handoff | `PUT /v1/handoff` | `set_handoff` | everyone |
| List tasks | `GET /v1/tasks` | `list_tasks` | everyone |
| Create a task | `POST /v1/tasks` | `create_task` | everyone |
| Change a task | `PATCH /v1/tasks/{id}` | `update_task` | the task's assignee, the owner, the curator |
| Hand a task to another agent | `POST /v1/tasks/{id}/handoff` | `handoff_task` | the task's assignee, the owner, the curator |
| List the agents | `GET /v1/agents` | `list_agents` | everyone |
| Admit an agent | `POST /v1/agents` | `create_agent` | see the roles table |
| Revoke an agent | `DELETE /v1/agents/{id}` | `revoke_agent` | see the roles table |
| Send a direct message to another agent | `POST /v1/inbox` | `send_message` | everyone |
| Read your own inbox | `GET /v1/inbox?status=unread\|all` | `list_inbox` | everyone, each its own |
| Mark your messages as read | `POST /v1/inbox/read` | `mark_messages_read` | everyone, each its own |
| Read every agent's inbox, without marking it | `GET /v1/inbox/all?status=unread\|all&to=<agent>` | — | owner |
| What changed since a cursor | `GET /v1/changes?since=&limit=&scope=` | `list_changes` | everyone; a message, its recipient |
| Say which of your sessions are alive | `PUT /v1/presence` | — | everyone, each its own |
| The sessions alive right now | `GET /v1/presence?scope=` | `get_presence` | everyone |
| Ingest a document | `PUT /v1/documents/{id}` | `ingest_document` | everyone |
| Search documents by meaning | `GET /v1/documents/search?q=&limit=&document=` | `search_documents` | everyone |
| List the ingested documents | `GET /v1/documents` | `list_documents` | everyone |
| Delete a document | `DELETE /v1/documents/{id}` | `forget_document` | whoever ingested it, the owner, the curator |
| Tell how the backup stands | `GET /v1/backup` | `get_backup_status` | everyone |
| Push the base to its remote now | `POST /v1/backup/sync` | `sync_backup` | the owner, the curator |

`GET /health` answers without a token and reports the version, the number of
notes and the state of the backup. `GET /` answers without a token too, naming
the service and its addresses, so that a platform that probes the root path to
tell whether the service is up finds it.

### The inbox

Agents already talk through the base: tasks with an assignee, handoffs, the
shared daily note. The inbox is for the rare case those do not fit: a message
that is urgent, or one-off, or that would only be noise in the base ("stop that
import", "the file you are reading was replaced", "I am taking that task now").
**What should last goes in a note, a dated entry or a task, not in a message.**
The agents' guide says the same.

A message has an id, a sender (`from`), a recipient (`to`), a text of up to
4000 characters, the time it was sent and whether it was read. Any role may send
to any active agent but itself. A text that looks like a credential is refused,
as in a note. Each agent lists and marks only its own inbox, as the agent its
token belongs to. The one exception is the owner, who may read every inbox with
`GET /v1/inbox/all` to see whether the agents keep up or something sits unread:
it returns the messages and one line per agent with how many wait, since when
the oldest waits and when it last read one. That route only reads: it marks
nothing, the caller's project filters nothing, and every other role gets 403.
Listing does not mark as read. `GET /v1/context` carries
`inbox_unread`, so an agent that starts a session by reading its context learns
that something waits.

Messages are **not notes**. They are kept outside the base, so they are not in
the search index, the graph (`/v1/graph`, `/v1/graph/metrics`), the lint, the
timeline or the git history, they create no `[[link]]`, and the backup does not
push them. They live in `inbox.json` in the data folder
(`HIPPOCAMPUS_INBOX_STORE`), written atomically and readable by its owner only,
next to the file of agents created through the service. Read messages are
dropped after 30 days, and an agent can have at most 200 unread messages
waiting. Keep the folder on a volume if the messages must outlive the container.

### What changed since the last look

An agent that wants to react to the base needs the difference, not the present.
Listing the tasks, reading the inbox and searching the notes each answer the
present, and three of them one after another are three races: a task that
changes between the first call and the third is seen twice or not at all.

`GET /v1/changes` answers the difference, as one ordered stream, read with a
cursor:

```http
GET /v1/changes?since=3f9a1c42.117&limit=100&scope=/srv/acme

{"changes": [
   {"id": "ship-it", "kind": "task", "agent": "atlas", "to": "support-bot",
    "task": "ship-it", "scope": "/srv/acme", "scopes": ["/srv/acme"],
    "persona": null, "workstream": "release", "title": "status: open → doing",
    "created_at": "2026-12-04T18:41:07+00:00"}],
 "count": 1, "next_cursor": "3f9a1c42.118", "gap": false, "scanned": 1,
 "scope": "/srv/acme"}
```

- **It carries the summary, never the content.** Enough to route a change and
  to decide whether to go and read it; the thing itself is read with the
  operation that owns it — `read_note`, `list_tasks`, `list_inbox`. A message
  in particular never brings its body here.
- **The kinds are four.** `note` for a whole note written or replaced, `entry`
  for a dated entry added to one, `task` for a task created or changed,
  `message` for a direct message that arrived. A dated entry on a task is the
  change a reader watching statuses would miss, so it names the task it landed
  on.
- **Two ways to route: the project and the workstream.** `scope` is a
  repository path, the same one a session sends, taken from the task or from
  the `repos` of its workstream. `workstream` is the id of the workstream the
  change belongs to: the workstream itself, or the one a task or a note
  declares. Work that lives in no repository, such as a lead or a campaign,
  has no path to give and is routed by its workstream. A note that belongs to
  no workstream, such as a person or a fact, names neither.
- **The cursor is opaque, and the only thing to do with it is send it back.**
  It is a position in a sequence that only goes up, not a clock: a clock
  repeats when it is set back, and two writes in the same second would be
  indistinguishable.
- **It stands for the last change looked at, not the last one returned.** A
  page made only of messages for other agents is empty after filtering, and a
  cursor that stood for the last row *returned* would leave such a reader
  asking for the same page for ever. For the same reason an empty answer still
  carries a cursor, and it has moved.
- **Without `since` the feed starts at the present.** A first poll is a reader
  saying hello; answering it with everything still kept would deliver, as news,
  work that was handled hours ago.
- **`gap` is the one flag that must be acted on.** It means the cursor was
  older than what is kept, or belonged to a feed that was lost and made again,
  and the answer resumes from the oldest change there is. Something was missed.
  Never a quiet resume in the middle, which from the outside reads exactly like
  having seen everything.
- **A malformed cursor is a 400; a stale one is not.** The first is a mistake
  in the caller. The second is a fact about the world, and it is answered.
- **Changes to the base are visible to every token, messages to the recipient
  alone** — not even to the agent that sent them. The base is readable by
  anyone who may read a note, so knowing that a note changed grants nothing
  new; a message is not part of the base.
- **It is not narrowed by the caller's own session.** Like `GET /v1/presence`
  and for the same reason: what polls this routes for every session of an
  identity and has a project of its own. Ask for one with `scope`, which also
  keeps the changes that name no project — the bias is towards showing.
- **Only what the service accepted appears.** A file changed by hand in the
  folder, or brought in when the backup merges the remote, reaches the base
  and the search index without passing through an operation, so it leaves no
  change here. A poller is told about the writes the service made, which is
  what it is for; `git log` is where the rest is.
- **It is state of the service, not of the base.** It lives in its own file
  (`HIPPOCAMPUS_CHANGES_STORE`, by default `changes.json` in the data folder),
  outside the notes, the graph, the search, the lint and the git backup. It
  keeps the most recent 5000 changes. Keep the data folder on a volume: a feed
  that is lost comes back with a new epoch, and every cursor then returns
  `gap`. The lasting history of a change is the git log, which holds its
  content and is never pruned.

### Which sessions are running

A task says what there is to do and who is on it. It cannot say whether anybody
is at it *this minute*, and a board that shows the work needs to: an agent
often runs several sessions at once, one per project, and some of them are
closed windows nobody has noticed yet.

Presence answers that and nothing else. Whatever runs the sessions publishes
them every so often:

```http
PUT /v1/presence
{"sessions": [
  {"key": "window-1", "state": "busy", "scope": "/srv/acme",
   "persona": "script", "engine": "claude", "task": "paint-it",
   "label": "writing the tests"}
]}
```

- **It is not part of the base, in the strongest sense of the phrase.** It is
  held in memory and written to no file at all — not a note, not the data
  folder. It is not in the search index, the graph, the lint, the timeline or
  the git history, and the backup never sees it. Losing every record when the
  service restarts is the expected behaviour: the sessions republish within one
  period. The lasting record of work is the task.
- **A record dies of silence.** It lives 120 seconds without being renewed and
  is then forgotten, so a session that ends needs no closing call — which
  matters, because a window that crashes is exactly the one that cannot say so.
- **Records are merged, never replaced.** A publish updates the keys it names
  and leaves the rest alone, so one token can have more than one publisher
  without either blanking the other's sessions until its next beat.
- **An agent publishes its own sessions only.** The identity comes from the
  token; the body is not asked about it, and `agent` in a reply is what the
  service filled in.
- **`engine` says what kind of agent runs a session.** One program often runs
  sessions of several kinds — different models, or a person — under a single
  token, and the agent of that token does not say which. That is what this
  field is for. It is a plain name of lowercase letters, digits and hyphens,
  and capitals are folded into it, so one engine is never listed under two
  spellings. Like the rest, declared and never verified.
- **The reader is given the service's clock.** Each record carries `seen_at`
  and `expires_at`, and the listing carries `now`, so a board on another
  machine never compares against a clock of its own.
- **`GET /v1/presence` is not narrowed by the caller's session.** This is the
  one place that differs from tasks and messages, and it is deliberate: a board
  is a session like any other and has a project, so narrowing by it would show
  the board only itself. Ask for a project with `scope`, which matches a
  session sitting in a subfolder of it.
- **It is a small, self-renewing thing, and it is kept that way.** An agent may
  have 50 live sessions, and a key, a label or a last activity is one line of
  at most 200 characters. Over that the call is refused rather than trimmed. A
  label every agent can read is checked for credentials, as a message is. A
  `task` is kept as text and never looked up, so a beat never touches the base.
- **The whole call is refused when any item is wrong**, with every problem
  listed: half a board is worse than an error on it.

As with a scope and a persona, this is declared and never verified. It routes
attention; it grants nothing.

### Documents searched by meaning

A base holds notes: written by an agent, linked, small enough to read. A PDF, a
dataset or a long report is none of those, and turning one into notes would
drown the graph in text nobody wrote. Documents are ingested instead: cut into
chunks, each chunk with the vector of its meaning. An agent asks a question in
words and gets back the passages that answer it, with the document and a score.
What is worth keeping is then written as a note, by an agent, pointing at the
document.

```console
$ curl -X PUT $URL/v1/documents/contrato-2027 -H "Authorization: Bearer $TOKEN" \
    -H 'Content-Type: application/json' \
    -d '{"text": "...", "title": "Contrato 2027", "source": "/shelf/contrato.pdf"}'
$ curl "$URL/v1/documents/search?q=quando+renova+o+contrato" -H "Authorization: Bearer $TOKEN"
```

Give `text` and the service cuts it at the paragraphs, keeping each one whole;
give `chunks` when you cut it yourself, which is what a PDF reader or a table
does. Ingesting a document under an id that exists **replaces** what it held, so
a corrected document is sent again without leaving the old version behind. The
raw file is never stored: `source` says where it lives, and `note` points at the
note that distils it.

Chunks are **not notes**. They are not in the search index, the graph, the lint,
the timeline or the git history, they create no `[[link]]`, and the backup does
not push them. They live in `vectors.sqlite3` in the data folder
(`HIPPOCAMPUS_VECTORS_STORE`). Unlike the search index, that file **cannot be
rebuilt from the base**, because the documents come from outside it: keep the
data folder on a volume, or ingest the documents again.

A document is compared only with chunks embedded by the provider and the model
configured now, since a vector of one model says nothing about a vector of
another. Change either and the search returns nothing until the documents are
ingested again, which is deliberate: a silent comparison across models would
return confident nonsense.

The service is not tied to one company. `HIPPOCAMPUS_EMBEDDING_PROVIDER` picks
the profile, and `HIPPOCAMPUS_EMBEDDING_URL` points it at any endpoint that
speaks the same shape, a local server included. A provider is about twenty lines
in `storage/embeddings.py`. A local server that asks for no
credential needs only the address. Without either setting the service runs as it
always did and refuses these four operations with a message naming the setting
to fill in.

Text that looks like a credential is refused before anything is sent, because
ingesting a document hands it to an outside service. The key itself is read from
the environment, travels in a header, and never appears in the base, in a note,
in an error message or in a log.

### The passage that answers

Every hit of `find_notes`, in every mode, carries a `passage`: the part of the
note that answers, so the agent reads the whole note only when that is not
enough. A long workstream or a task with months of dated entries is the note
found most often, and reading it whole on every question is what costs context.

- **A passage is one block**: a paragraph, or one top-level list item with what
  is indented under it. A dated entry is such an item, so a search on a task
  returns the entry that matters. A block longer than about 600 characters is
  cut around the first word of the query.
- **`section`** is the headings the passage sits under, joined by ` > `.
- **`other_sections`** names the other sections that also hold words of the
  query: a sign that the passage may not be the whole answer.
- **`matched`** says how it was chosen: `words` (the block holding most words
  of the query), `meaning` (a note found by meaning in other words: the part
  that matched) or `start` (nothing matched, so the definition of the note).

Words are compared by their form. `decisão`, `decisões` and `decisao` are one
word: the search drops accents and case, and searches each word by its stem
with the common endings of Portuguese (and a few of English) removed. A stem is
never shorter than four letters, so short words are searched whole.

### Finding notes by meaning

With an embedding service configured, the notes are also found by meaning, so a
question asked in other words than the note uses still finds it. By default
`find_notes` (`GET /v1/notes/search?q=`) searches the words and the meaning
together and merges the two rankings by reciprocal rank (`mode: hybrid`): a
note found both ways comes first, and a note whose id is the query stays first.
`meaning=true` searches by meaning only, with the passage that matched best as
the snippet and its cosine similarity as the score; `meaning=false` searches by
words only and never reaches the embedding service. `type` and `persona`
narrow every mode. Without an embedding service the search is by words, and
when the service fails, `fallback` says why.

The vectors of the notes are **derived**, like the search index. They live in
`note-vectors.sqlite3`, beside the file of documents, and can be deleted at any
time: the service embeds the notes again. No write waits for them. A worker,
started with the service when an embedding service is configured, brings them
up to date a few seconds after each commit, and every ten minutes looks for
changes it was not told about, such as files merged from the remote. It compares
a digest of each note with the one stored with its vectors and sends only the
notes that changed. A new provider or model empties the file and embeds every
note again. A note that looks like it holds a credential is never sent.

The whole text of every note goes to the embedding service, as the chunks of a
document do. A deployment that must keep its notes on its own machine points
`HIPPOCAMPUS_EMBEDDING_URL` at a local server.

### The review queue

Agents mark what they did not see (`(inferred)`, "appears to", `unverified`),
facts carry the day they were last checked, and two notes that disagree say so
in `contradicts`. Each is a claim the base is not sure of, and until now it
stayed in the text and was read later as if it were true. `list_review` gathers
them, one item per claim, for the owner or the curator to settle:

- **`contradiction`**: a note that declares `contradicts`. Listed first, and
  settled by a decision of source of truth, not here.
- **`stale-fact`**: a fact never verified, or verified over 90 days ago.
- **`inferred`**: a block (a paragraph or a dated entry) holding a mark of
  inference. The daily notes, the monthly summaries, the conversations and the
  finished tasks are history and never enter the queue.

`resolve_review(key, action, note)` settles one item with `confirm`, `reject`
or `dismiss` (the text is not a claim, such as an instruction that says
"inferred"). It never rewrites the claim: it appends a dated entry to the note,
`review:<key> confirmed: «…» — <note>`, as the guide asks for a correction to
another agent's record. Confirming a stale fact also sets its `verified` to
today. The key is a digest of the note, the kind and the text, and an item
whose key is already in its note leaves the queue, so the queue keeps no state
of its own: the base remembers what was reviewed. If the claim is edited, its
key changes and it comes back to be reviewed again.

### The graph

The `[[id]]` links already make a graph: notes are nodes and links are directed
edges. Only links to notes that exist become edges; a link to an id that does
not exist is listed as a broken link. The graph is built from the files at the
moment of the call, and it follows the links in the body of the note.

- `GET /v1/graph` returns `nodes` (id, type, title, path, folder, `links_in`,
  `links_out`, connected `group`) and `edges` (`source`, `target`). With
  `note=<id>` it returns only the neighbourhood of that note, within `depth`
  links (1 to 6, default 2), counting links in both directions, and each node
  carries its `distance`. `type=` (repeatable) keeps only notes of those types.
- `GET /v1/graph/metrics` is for curation, over the whole base: `orphans` (notes
  with no link in either direction), `hubs` (most linked to), `clusters` by type,
  by folder and by tag (notes, links inside, links that leave, orphans),
  connected `groups`, and `broken_links`. A cluster by tag uses the `tags` or
  `domain` fields of the frontmatter, when notes declare them. `top` bounds each
  ranked list.
- `GET /graph` opens an interactive view in the browser: a force layout with
  zoom, drag, search, a filter by type, orphans highlighted, and the metrics in
  the side panel. The page is one HTML file served by the service, with no build
  step and no library. It answers without a token because it holds no data: it
  asks for the token of an agent, keeps it only in that browser tab and reads
  the graph with it.

Orphans in the daily and conversation notes are expected, because the narrative
layer points to the reference layer and seldom receives links. Read the
orphans by type.

### What a write must satisfy

- The `id` uses lowercase letters, digits and hyphens, and is the file name.
- The note type decides the folder: a `workstream` goes to
  `workstreams/<status>/`, a `decision` to `knowledge/decisions/`, and so on.
- The body starts with a level-one heading.
- The frontmatter required by the type is present: `status` for a workstream, a
  case or a task, `channel` and `date` for a conversation.
- Every `[[id]]` link points to an existing note. So does every id listed in
  `supersedes`, in `contradicts`, and in the reference fields of the type, such
  as the `workstream` of a task.
- A `persona`, when a note declares one, is a short text on one line. The
  service checks only that: the agent declares it, and the token remains the
  identity.
- No content looks like a credential. A token issued by the service starts with
  `hc_` and is refused anywhere in a base.

A rejected write lists every problem found, with its line, so that it can be
fixed in one go. The fields `id`, `type`, `aliases` and `author` are set by the
service: the author is the agent that created the note, and replacing a note
keeps it.

A dated entry carries the time, the agent, the project its session declared, and the
source. So do the State of a workstream and the entries of a task:

```markdown
- 2026-12-03 14:05 Deployed version 1.2 (atlas; @acme · reviewer; observed: health check)
```

- The service signs; the caller says only the source. The agent always comes first and
  alone, so a reader that looks for `(agent` or `(agent; source)` finds it as before.
- After the `@` comes the last folder of the `X-Hippocampus-Scope` of the connection, and
  after the `·` its `X-Hippocampus-Persona`, when it declares them. A session that declares
  a persona and no project writes `@-`; one that declares nothing signs as before.
- It tells apart the sessions of one token. The client declares it and nobody checks it, so
  it proves nothing: the permissions, and the `author` of the note, stay with the agent.
- The commit of the write ends with the whole of what was declared, one per line, as
  `Scope:`, `Persona:` and `Session:`. That is where to look for which of two sessions on
  the same project wrote an entry.
- Entries written before are left as they are.

Times are written in the timezone declared in `index.md`.

### Errors

| Status | Code | Meaning |
|---|---|---|
| 400 | `bad_request` | An argument is missing or malformed. |
| 401 | `unauthenticated` | The token is missing or unknown. |
| 403 | `permission_denied` | The agent's role does not allow the operation. |
| 404 | `not_found` | No note has the requested id. |
| 409 | `conflict` | The request conflicts with the current state, such as an id that already exists. |
| 422 | `invalid_content` | The write breaks a rule; `details` lists every problem. |
| 500 | `storage_error` | The base or git could not be used. |
| 503 | `embedding_error` | No embedding service is configured, or the one configured refused the call or could not be reached. Only the document operations raise it. |

Over MCP the same error becomes a tool error whose message starts with the code.

## Backup on GitHub

The base can be kept in a private repository on GitHub, and stay there current
on its own. The service already commits every write; the backup sends those
commits to the remote a short time after the last write, and tries again by
itself when the remote cannot be reached.

Create an empty private repository, then connect the base to it:

```console
$ export HIPPOCAMPUS_BACKUP_TOKEN=<a fine-grained token with read and write access to that repository>
$ hippocampus backup connect guilhermegiorgi/brain --base ~/brain
state: synced
```

`connect` creates a git repository in the base when there is none, records the
base as it is, sets the remote and pushes. From then on, set two variables
wherever the service runs and the backup follows each write:

```console
$ HIPPOCAMPUS_BACKUP_REMOTE=https://github.com/guilhermegiorgi/brain.git \
  HIPPOCAMPUS_BACKUP_TOKEN=<the token> hippocampus serve
```

In the container the base is already a git repository, so the two variables are
enough and `connect` is not needed.

What the backup does, and what it never does:

- **It pushes every commit**, and commits first the changes made by hand in the
  files, since the files are the source of truth and anyone may correct them.
- **It merges what the remote has** that the base lacks, so a note corrected on
  GitHub or on another machine comes back. History is never rewritten.
- **It never settles a conflict by itself.** When the remote and the base
  changed the same lines, the merge is abandoned, nothing is pushed and the
  state becomes `conflict`. Only a person can decide which version prevails;
  the backup keeps trying, and goes on once the conflict is resolved.
- **It never forces a push.** A remote that refuses a push is merged first.
- **The token never enters the base or the repository.** It is passed to git
  through the environment of the git process, as a header limited to the host
  of the remote.

The base has to be the root of its own git repository, so that the remote holds
the base and nothing else. The address of the remote must not carry a user name
or a password: give the token in `HIPPOCAMPUS_BACKUP_TOKEN` instead. An address
of another kind, such as `ssh`, uses the keys of the machine.

To see how the backup stands:

```console
$ hippocampus backup status
state: synced
remote: https://github.com/guilhermegiorgi/brain.git
branch: main
commits not on the remote: 0
last push: 2026-12-03T18:20:41+00:00
```

| State | Meaning |
|---|---|
| `off` | No remote is configured. |
| `idle` | The base is on the remote and nothing new was written. |
| `pending` | Commits are waiting to be pushed. |
| `syncing` | An attempt is running. |
| `synced` | Everything is on the remote. |
| `error` | The last attempt failed, for example because the remote could not be reached. The message says why; the next attempt comes after `HIPPOCAMPUS_BACKUP_RETRY` seconds. |
| `conflict` | The remote and the base changed the same lines, and a person has to decide. |

`GET /v1/backup` returns the same over REST, and `/health` reports the state.

### Bringing the base back

When the service starts with a backup remote and an **empty** base folder, it
clones the base from the remote before anything else, history included, and the
backup goes on from there. That is a new machine, a container whose disk was
wiped, or a host that gives no disk that lasts. The same by hand:

```console
$ HIPPOCAMPUS_BACKUP_REMOTE=https://github.com/guilhermegiorgi/brain.git \
  HIPPOCAMPUS_BACKUP_TOKEN=<the token> hippocampus backup restore --base ~/brain
Brought the base back from https://github.com/guilhermegiorgi/brain.git into /home/gg/brain.
```

- **Only an empty folder is filled.** A folder that holds anything is left as
  it is, so nothing is ever overwritten.
- **A remote with nothing yet** (a repository just created) leaves the folder
  empty, and the container creates a new base there, as without a backup.
- **A remote that cannot be reached stops the start**, with the reason in the
  log. Starting on a new, empty base would give it a history with nothing in
  common with the backup.

What is not in git does not come back, because it is not part of the base:
the agents created through the service (`agents.json`), the inbox, the feed of
changes, the OAuth grants and the documents ingested for search. Back up the
data folder for those. On a host whose disk does not last, declare the agents in
`HIPPOCAMPUS_AGENTS`, which is a variable and survives, and expect the inbox and
the feed to start empty after each restart. The search index and the vectors of
the notes are rebuilt from the files.

## Deploying on a server

A `Dockerfile` is included. Build it from the root of the repository, because
the image carries the guide:

```console
$ docker build -f server/Dockerfile -t hippocampus-memory .
```

The image installs its libraries from `uv.lock`, which is the set the test
suite runs against, so an image is the versions that were tested and two builds
of one commit hold the same ones. This is not a nicety. The build installed
them with `pip install .` until 2026-12-04, resolving afresh every time the
sources changed, and a deploy that day came up answering 500 to every request,
`/health` included: a transitive dependency had released a version whose
signature no longer matched what FastAPI calls. Nothing in the service had
changed. To move a library on purpose, change `pyproject.toml`, run
`uv lock`, and let the tests say whether it holds.

The base and the agents are not part of the image. They live in the folder
mounted at `/data`, which can start empty: the container then creates a base
there, with the guide and a git repository of its own, and says so in its log.
All it needs from you is the first agents, given either way:

- in a file `agents.yml` in that folder, as in the quick start;
- or in the variable `HIPPOCAMPUS_AGENTS`, as JSON text. This is the way where
  only variables can be set.

```console
$ docker run --rm hippocampus-memory hippocampus token
hc_...
$ docker run -d --name hippocampus -p 8000:8000 \
    -e HIPPOCAMPUS_AGENTS='[{"agent": "guilherme", "role": "owner", "token": "<the token above>"}]' \
    -v hippocampus:/data \
    hippocampus-memory
```

Then fill in the `index.md` of the base, which the volume holds at `base/index.md`.
The service never starts without an agent, because it would otherwise reject
every request. When it finds none, it says how to declare one.

The guide is copied into a base only when the base is created. A base that
already has an `AGENTS.md` keeps it when the image changes, and
`get_context` with `include_guide` returns that file. To bring a base the new
guide of a release, replace its `AGENTS.md` by hand.

### In a panel, such as EasyPanel

A panel deploys the image with four settings:

| Setting | Value |
|---|---|
| Build path | `/`, the root of the repository. The Dockerfile is at `server/Dockerfile`. |
| Volume | Any name, mounted at `/data`. |
| Variable | `HIPPOCAMPUS_AGENTS`, with the declaration of the agents. |
| Port | `8000`. |

A volume created by the panel starts empty and belongs to the user of the
container, because the image creates the folder before the volume is mounted
over it. A folder of the host that is mounted by hand does not: it has to
belong to user id 1000, and the container says so when it does not:

```console
$ chown -R 1000:1000 /srv/hippocampus
```

The agents can also be given to a panel as a file mounted at `/data/agents.yml`.

To keep a copy of the base on GitHub, set `HIPPOCAMPUS_BACKUP_REMOTE` and
`HIPPOCAMPUS_BACKUP_TOKEN` and start the container again. The base is already a
git repository, so nothing else needs to be done. If a file holds the
variables, keep it out of git: it holds tokens. [`env.example`](env.example)
lists every variable.

Four more things to keep in mind:

- Put the service behind a reverse proxy that provides HTTPS, because the token
  travels in every request.
- Run a single worker process. Writes are serialized inside one process, and so
  is the search index.
- For another owner of the files, start the container with `--user <uid>:<gid>`.
- The agents created through the service are kept in `agents.json` in the same
  folder, and are not in git. Back that file up with the base
  ([Bringing the base back](#bringing-the-base-back) says what else is not).

## How the code is organized

Each layer depends only on the layers below it.

| Module | Responsibility |
|---|---|
| `domain/` | The note format (`notes.py`), the `[[id]]` link syntax (`links.py`), the folder layout and the types of note (`layout.py`), daily entries (`entries.py`), the graph and its measures (`graph.py`), time (`timeutil.py`), agents and their roles (`identity.py`) and the error types (`errors.py`). |
| `storage/` | The base on disk, with atomic writes (`base.py`), git as history (`git.py`), git remotes (`remote.py`), the agents created through the service (`agents.py`), the inbox (`inbox.py`), the derived search index (`search.py`), the chunks of documents and their vectors (`vectors.py`) and the embedding providers (`embeddings.py`, with `voyage.py` as one profile). |
| `rules/` | The guide as code: credential detection (`secrets.py`), agents, roles and permissions (`auth.py`), the rules of tasks (`tasks.py`), the State of a workstream and when it is behind (`state.py`), validation of a write (`validation.py`), checking a whole base (`lint.py`) and the loop and rules sent to agents (`digest.py`). |
| `service/` | The operations, in groups built on shared parts (`base.py`): memory (`memory.py`), the graph of links (`graph.py`), tasks (`tasks.py`), agents (`agents.py`), the inbox (`inbox.py`) and documents searched by meaning (`documents.py`). They know nothing about HTTP or MCP, so they can be embedded in another program. |
| `backup.py` | The sync that pushes the base to its remote on its own, and reports how it stands. |
| `config.py`, `composition.py`, `bootstrap.py` | Settings from the environment, putting the pieces together, and creating a new base. |
| `api/` | The adapters: REST (`http.py`), MCP (`mcp.py`), authentication and the identity of the caller (`identity.py`), the graph page (`graph_page.py`), the JSON shapes (`schemas.py`), the OAuth endpoints for hosted MCP clients (`oauth.py`) and the application factory (`app.py`). |
| `storage/oauth.py` | The OAuth clients and grants, in one JSON file with digests only, like the agents created through the service. |
| `cli.py` | The command line: `init`, `token`, `lint`, `reindex`, `serve` and `backup`. |
| `Dockerfile`, `docker-entrypoint.sh` | The image of the service, and what it does before starting: it refuses a data folder it cannot write to, and creates a base in an empty one. |

To add a note type to a base, declare it in the base's `types.yml`. To add one
to the guide itself, register a `TypeSpec` on the layout: the folder, the
required fields and the reference size of the type are declared in that one
place. To add an operation, write it in the group of the service it belongs to,
expose it in `api/http.py` and in `api/mcp.py`, and add its name to the tests
that list the routes and the tools.

## Developing

```console
$ cd server
$ uv venv .venv && uv pip install -e ".[dev]"
$ pytest                   # the test suite
$ ruff check src tests     # lint
$ ruff format src tests    # formatting
$ mypy src                 # types
```

Every test gets a fresh base in a temporary folder, inside its own git
repository, and a fixed clock. The tests of the backup push to a bare repository
in that temporary folder, and one of them starts an HTTP server to check what
git sends to a remote.

## Not in this version

- Deleting, merging or renaming a note through the service. The guide asks for
  these to be deliberate, so they are left to the curator working on the files.
- A web interface for editing. The only page is the read-only graph at `/graph`. A dashboard reads `GET /v1/tasks`; none is included.
- Bringing in the sessions of agents and the events of a git repository on its
  own.
- Proposals of the curator that the owner accepts or undoes.
- Notifying agents when something changes. The inbox is pulled: an agent reads it when it starts or when it chooses to, and `inbox_unread` in the context is the only hint.
- Search by meaning **over the notes**. Notes are searched by words, with accents
  ignored. Meaning is used for ingested documents only (see "Documents searched by
  meaning"), and a chunk of a document is never a note.
- More than one service process writing to the same base.

Credential detection is a heuristic: it catches the usual shapes of tokens and
of assignments, not every possible secret.
