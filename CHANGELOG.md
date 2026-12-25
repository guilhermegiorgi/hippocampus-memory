# Changelog

## 0.8.0 (2026-12-25)

### Added

- A write says which session made it. One token serves many sessions, and what
  they wrote was all signed with the same id. The signature of an entry, of a
  State and of a change to a task now carries the project and the persona the
  connection declares, as in `(atlas; @acme · reviewer; phone)`. The agent still
  comes first, so whatever reads the old form reads this one, and the
  permissions still follow the agent alone. The commit keeps the whole path, the
  persona and the session (#50).

- A message says which session sent it, in `from_scope`, `from_persona` and
  `from_session`, so that an answer can reach that session (#50).

### Fixed

- Changing the token of an agent ends the OAuth access the old token approved.
  An agent that was revoked and created again under the same id got back the
  connections it had before, and a token changed in the configuration ended
  none of them. After the update, clients approved before such a change have to
  connect again (#50).

- A project path with accents is read right when the client sends the header in
  Latin-1 (#50).

## 0.7.0 (2026-12-25)

### Added

- `update_state` (`POST /v1/workstreams/{id}/state`) says where a workstream
  stands now, with the next action and what is open. Any agent may use it on any
  workstream. Until now an agent that did not create the note could only append
  entries, which leave the State as it was, so a base full of fresh entries read
  as out of date. The States written before stay in the note as history (#48).

- `get_context` returns `attention`: what was left behind in the caller's
  project (a State older than the work, idle or overdue tasks, messages unread
  for days, a project without a workstream), each with the operation that
  settles it, and a count by other project of the same agent (#48).

- Every write answers with a `follow_up`, saying when it left the State of the
  workstream behind and, on a decision, which unfinished tasks it may change
  (#48).

- `update_task` takes `workstream`, to put a task in a workstream or take it out
  (#48).

- `lint` reports `state-behind`, `task-idle` and `state-blocks` (#48).

- `examples/hooks/follow.py`, a hook for Claude Code and Codex: it reminds the
  agent of commits made without a record and, when a turn ends with work
  unrecorded or a State behind, asks once for it to be settled (#48).

### Changed

- A State is recognized in more of the forms agents write it: inside a dated
  entry, and with a time or a remark after the date. The project context returns
  a longer excerpt, with `next`, `open` and `state_behind` (#48).

- The guide, the rules sent to agents and the MCP instructions ask for the State
  to be updated as the work moves, and for a decision to be followed by the
  tasks it changes (#48).

## 0.6.0 (2026-12-18)

### Added

- The service brings a base back from its backup. When it starts with
  `HIPPOCAMPUS_BACKUP_REMOTE` set and an empty base folder, it clones the base
  from the remote, history included, before anything else, and the backup goes
  on from there. `hippocampus backup restore` does the same by hand. A folder
  that holds anything is never touched; a remote that cannot be reached stops
  the start instead of creating a new base beside the backup.

- The image is published to the GitHub Container Registry for x86 and ARM
  machines, at every release and on the main branch:
  `ghcr.io/guilhermegiorgi/hippocampus-memory`.

- A documentation site, published by GitHub Pages from `docs/`, in English and
  Portuguese: hosting for free (Oracle Always Free, a computer at home with
  Cloudflare Tunnel), connecting each client (Claude, ChatGPT, Gemini, Notion,
  Codex), embeddings at no cost with Ollama or Gemini, and reading the memory
  in Obsidian.

### Fixed

- A container started with an empty volume and a backup remote that already
  held a base created a new base, whose history had nothing in common with the
  remote, and the backup then failed on every attempt.

## 0.5.0 (2026-12-14)

### Added

- A review queue for the claims the base is not sure of: `list_review` (`GET
  /v1/review`) lists the blocks marked as inferred, the facts never verified or
  verified over 90 days ago and the notes that declare `contradicts`, one item
  per claim. `resolve_review` (`POST /v1/review/{key}`, owner and curator)
  confirms, rejects or dismisses one with a dated entry in its note, and never
  rewrites the claim; confirming a fact sets its `verified` to today.

- Every hit of `find_notes` carries the `passage` that answers: the paragraph
  or dated entry, the `section` it sits under and the `other_sections` that
  mention the words too, so the whole note is read only when that is not
  enough.

### Changed

- The search by words compares words by their form: `decisão`, `decisões` and
  `decisao` find each other. Each word is searched by its stem, with the common
  endings of Portuguese and a few of English removed.

## 0.4.1 (2026-12-14)

### Fixed

- Any `update_task` on a finished task — a note, a triage — moved its `closed`
  day to the day of the call. The closing day now changes only when the status
  does. Found in production on 2026-12-14, when marking a task as triaged moved
  its `closed` from 2026-12-03 to 2026-12-14.

### Added

- `update_task` takes `closed` to correct the day a finished task was closed:
  only the owner or the curator, only with a note saying why, never before the
  task was opened or in the future. It is how a day moved by the bug above is
  put back without reopening the task.

## 0.4.0 (2026-12-13)

### Added

- An optional session per connection, for whoever runs several sessions of the
  same agent on one project: the `X-Hippocampus-Session` header names the
  connection, `send_message` takes `session` to address one of the recipient's
  sessions (its `key` in `get_presence`), and `list_inbox` puts what is for
  another session in `other_sessions`. `mark_messages_read` without ids leaves
  those unread, and the feed carries the `session` of a message. A connection
  without the header is served exactly as before.

## 0.3.1 (2026-12-11)

### Added

- A finished task records the day it was triaged: `update_task` with
  `triaged`. The `task-triage` lint leaves it alone from then on, unless the
  task is reopened and closed again after that day. Until now the warning only
  went away when the body fell under 1 KB, so a task already reviewed, whose
  shortest summary was larger, stayed on the list for good (#41).

## 0.3.0 (2026-12-10)

### Added

- Every note now carries a `version`, and `write_note` accepts
  `expected_version`: a replacement over a note that changed since it was read
  is refused with a conflict (409) that gives the current version, instead of
  erasing the other agent's change. An empty value means the note must not
  exist yet. Replacing without it still works, with an `unchecked-replace`
  warning (#39).

### Changed

- With an embedding service configured, `find_notes` searches by words and by
  meaning together by default and merges both rankings (`mode: hybrid`).
  `meaning=true` keeps meaning only; `meaning=false` keeps words only (#39).
  In the merge, the words count only for notes that hold every word of the
  query, so a question in free words is not drowned by notes that merely say
  "the" or "of" (#40).
- Appending to the daily timeline answers with `author`, the agent that wrote
  the entry, and `day_author`, the agent that opened the day. `author` used to
  be the latter (#39).

## 0.2.0 (2026-12-10)

### Added

- Search notes by meaning: `find_notes` with `meaning=true` ranks notes by how
  close they are to the question. The vectors of the notes are derived, kept
  beside the documents and refreshed in the background after each commit.
  Without an embedding service the search falls back to words (#36).
- One session handoff per project: a session that declares its project writes
  and reads `handoffs/<project>.md`, so parallel sessions no longer erase each
  other's handoff. Sessions without a project keep `handoff.md` (#37).
- The owner and the curator can delete a note (`delete_note`,
  `DELETE /v1/notes/{id}`), with a reason (#33).
- A `workstream-title` lint warning, also returned on workstream writes, and
  `exclude_type` on the graph (#32).
- A `task-triage` lint warning for large tasks finished more than seven days
  ago (#31).
- Compact project context over MCP and REST, with task and decision
  sources (#28).
- Bilingual first-use guide and a copyable personal memory starter (#27).

### Changed

- A daily timeline entry now ends with its author and source, like the
  entries of every other note: `- 14:05 Text (agent; source)`. Readers that
  parse the daily notes see the attribution as part of the text (#35).
- Guide on concise memory writing and the seven-day triage of finished
  tasks (#30).

### Fixed

- A note of a type with a fixed file (`index`) must use that file's id.
  Another id was written over `index.md` (#35).
- Keep scoped tasks out of a project summary when their only connection is
  a shared workstream with no declared repository paths (#29).

## 0.1.0

### Added

- Apache 2.0 license, contribution guide, and security policy.
- English quickstart, fictional example base, authenticated MCP handoff demo,
  and a walkthrough for interoperable clients.
- Continuous integration with a test coverage report.

### Existing capabilities

- Markdown notes with typed frontmatter, wiki-links, validation, textual
  search, and a browsable graph.
- REST and MCP access, agent roles, bearer authentication, and OAuth for
  remote MCP clients.
- Assigned tasks, handoffs, project routing, direct messages, a change feed,
  and agent presence.
- Agent-attributed Git commits, optional Git backup, and optional document
  retrieval through a separate vector store.
