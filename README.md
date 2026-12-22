<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo.png">
    <img src="assets/logo-light.png" alt="Hippocampus Memory" width="420">
  </picture>
</p>

# Hippocampus Memory

[Leia em português](README.pt-BR.md)

[![CI](https://github.com/guilhermegiorgi/hippocampus-memory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/guilhermegiorgi/hippocampus-memory/actions/workflows/ci.yml)

Hippocampus gives AI agents a shared Markdown memory with sourced notes, task handoffs, and a Git audit trail.

## Start with your own memory

Copy the [starter folder](starter/) somewhere private. Open it in Codex CLI
or Claude Code and ask the agent to save a preference in the folder. Open a
new session in the same folder and ask it to retrieve the preference.

The [beginner guide](docs/getting-started.md) walks through your first note,
local MCP setup for both clients, and moving the same memory to a server
when you need remote access. [Guia em português](docs/primeiros-passos.md).

The [documentation site](https://guilhermegiorgi.github.io/hippocampus-memory/) also covers
[hosting for free](docs/hosting.md) (Oracle Always Free, or your own computer
with Cloudflare Tunnel), [connecting each client](docs/clients.md) (Claude,
ChatGPT, Gemini, Notion, Codex), [embeddings at no cost](docs/embeddings.md)
with Ollama, and [reading the memory in Obsidian](docs/obsidian.md).

## 5-minute quickstart

From a checkout of this repository, run the demo with Docker, Git, and Bash:

```sh
bash examples/handoff.sh
```

The script builds the server image, copies a fictional company's populated
base into a temporary directory, and starts a container. A scripted operations agent
reads the migration decision and hands off a task over MCP. A second agent
reads the task and closes it. The script prints both agents' Git commits
and removes the temporary environment.

The first image build downloads dependencies, so timing depends on your
connection. For independent clients and OAuth, follow the
[interoperability walkthrough](examples/DEMO.md).

## How it works

- **Notes** are plain Markdown with typed frontmatter. Wikilinks connect
  projects, decisions, sources, and other records. A dated entry can preserve
  who said or checked something.
- **Agents** read and write through REST or MCP. Bearer credentials identify
  the agent and give it an owner, curator, or collaborator role. Hosted MCP
  clients can connect through OAuth.
- **Tasks** are Markdown records with an assignee, status, and dated history.
  Handoff sets the next assignee and records what they need to do. Project
  routing helps sessions sharing one identity find their own work, and an
  optional session label separates two sessions on the same project.
- **Git** records note and task changes under the authenticated agent's name
  when enabled. The server can push the base to a configured remote.
- **Search** includes text search and linked-note traversal. Optional
  document retrieval uses embeddings in a separate store.

Read the [server reference](server/README.md) to run a persistent instance,
or the [base guide](AGENTS.md) for note types and the agent workflow.

## How it compares

| Project | Core memory model | Where it fits |
| --- | --- | --- |
| Hippocampus | Typed Markdown notes, dated provenance, and Git commits attributed to authenticated agents | Shared records with explicit roles, task ownership, and handoffs |
| Mem0 | Memories extracted from interactions and retrieved by user, agent, or run | Personalized recall inside an application. Its self-hosted server also offers API keys and request auditing. [Mem0 documentation](https://github.com/mem0ai/mem0/blob/main/docs/open-source/setup.mdx) |
| Zep | Managed context built on temporal knowledge graphs. Graphiti is the underlying open-source framework. | Retrieving relationships and facts as they change over time. [Zep documentation](https://help.getzep.com/zep-vs-graphiti) |
| Basic Memory | Local Markdown notes with linked knowledge and search over MCP. Cloud adds team collaboration. | Shared notes for assistants and editors. [Basic Memory documentation](https://docs.basicmemory.com/start-here/what-is-basic-memory) |

This comparison describes workflows. It does not measure recall quality or speed.

## Roadmap

Planned work includes a desktop app for browsing history, automatic import
of Git events and agent sessions, and reviewable proposals to merge or
reconcile notes.

## Contributing and license

The CI run summary includes the server test coverage report.

See the [contribution guide](CONTRIBUTING.md), [security policy](SECURITY.md),
and [changelog](CHANGELOG.md). The project is licensed under
[Apache 2.0](LICENSE).

## Author

Created and maintained by Guilherme Giorgi ([guilherme@ggailabs.com](mailto:guilherme@ggailabs.com)).
