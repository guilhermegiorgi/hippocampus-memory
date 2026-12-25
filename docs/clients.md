---
title: Connecting clients
parent: English
nav_order: 3
---

# Connecting your AIs
{: .no_toc }

Every client reaches the same endpoint, `https://<your address>/mcp`, and
proves who it is in one of two ways: a **token in a header**, or **OAuth**,
for clients where you cannot type a header. Both give the client the identity
of one agent of the base.

1. TOC
{:toc}

## One agent per AI

Give each AI an agent of its own, as a collaborator. Every note and every Git
commit then says which one wrote it, and you can revoke one without touching
the others.

- Ask an agent that already holds the owner token: *"create a collaborator
  agent called `notion`"*. It calls `create_agent`, and the token is shown once.
- Or print a token with `hippocampus token` and add the agent to
  `HIPPOCAMPUS_AGENTS`: `{"agent": "notion", "role": "collaborator", "token": "hc_..."}`.

For OAuth, set `HIPPOCAMPUS_PUBLIC_URL` to the address of the service (https,
no path). The consent page then asks for **the token of the agent** the client
will act as.

## At a glance

| Client | How it connects | Notes |
|---|---|---|
| Claude Code | Header | Command line, any plan. |
| Codex CLI | Header, from an environment variable | Command line. |
| Claude (claude.ai, desktop and mobile apps) | Header or OAuth | Custom connector. The Free plan allows one. |
| ChatGPT | OAuth | Custom MCP server, on the web. Plans as listed by OpenAI. |
| Gemini | OAuth | Tested with the Gemini app. |
| Notion AI | Custom MCP server | Business and Enterprise plans, enabled by an admin. |
| Anything else | REST with a header | Interactive reference at `/docs` on your server. |

## Claude Code

```console
$ claude mcp add --transport http hippocampus https://memory.example.com/mcp \
    --header "Authorization: Bearer hc_..."
```

## Codex CLI

```console
$ export HIPPOCAMPUS_TOKEN=hc_...
$ codex mcp add hippocampus --url https://memory.example.com/mcp \
    --bearer-token-env-var HIPPOCAMPUS_TOKEN
```

## Claude: claude.ai and the apps

In Claude, open **Customize → Connectors → Add custom connector**:

1. URL: `https://memory.example.com/mcp`. Claude only connects to the default
   HTTPS port.
2. Authentication: add a **request header** `Authorization` with the value
   `Bearer hc_...`. With `HIPPOCAMPUS_PUBLIC_URL` set, Claude can detect OAuth
   instead.
3. **Add**, then **Connect**.

The connector follows your account to the desktop and mobile apps. Source:
[Claude help center](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

## ChatGPT

ChatGPT adds a custom MCP server on the web, with OAuth. Set
`HIPPOCAMPUS_PUBLIC_URL`, add the server with the address
`https://memory.example.com/mcp`, and approve the connection on the consent
page with the token of the agent ChatGPT will be. Which plans have it, and
where the button is, has changed more than once: see
[OpenAI's guide](https://developers.openai.com/api/docs/guides/developer-mode).

{: .note }
> The OAuth of Hippocampus follows the MCP specification and works with the
> Gemini app. It has not been tested with ChatGPT yet.

## Gemini

Gemini adds a remote MCP server only through OAuth. Set
`HIPPOCAMPUS_PUBLIC_URL` and give Gemini the address of `/mcp`. Gemini
Enterprise wants a fixed client id and secret: the
[server reference](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md#connecting-a-hosted-mcp-client-oauth)
says how to get them.

## Notion AI

On Business and Enterprise plans, Notion AI can use a custom MCP server, once
an admin allows custom servers for the workspace:

- **Notion Agent:** in the chat, **All sources → MCP servers → Add MCP server**.
- **Custom Agents:** in the agent, **Tools & Access → Add connection → Custom
  MCP server**. Each Custom Agent needs its own connection.

Give the address of `/mcp` and, if Notion asks, the header
`Authorization: Bearer hc_...`, or set `HIPPOCAMPUS_PUBLIC_URL` for OAuth.
Notion then writes decisions, research and study notes into the base when you
ask it, or when a Custom Agent's trigger fires. It does not copy your pages on
its own. Source:
[Notion help center](https://www.notion.com/help/connect-mcp-servers-to-your-notion-agent).

{: .note }
> Not tested yet with Hippocampus. Tell us how it went in an
> [issue](https://github.com/guilhermegiorgi/hippocampus-memory/issues).

## What to tell the AI

Once connected, a client should call `get_context` first: it returns the
rules of the base, the tasks for that agent and the workstream of the task. A
short instruction for the custom instructions or system prompt of any client:

> You have a long-term memory in the Hippocampus MCP server. At the start of
> any work that takes more than one step, call `get_context` with the subject,
> and search with `find_notes` before asking me something that may already be
> recorded. Record decisions, deliveries and what you learned as you go, with
> the date and the source, following the rules `get_context` returns. Each time
> where the work stands changes, call `update_state` on its workstream. Do not
> wait for me to ask or for the session to end.

The full block for a new agent is in
[section 17 of the guide](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/AGENTS.md#17-instru%C3%A7%C3%A3o-para-o-agente-novo).

## Reminders while working (Claude Code and Codex)

An instruction is easy to forget in the middle of a long task. Both clients run
hooks, and [`examples/hooks/follow.py`](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/examples/hooks/follow.py)
is one that notices work nobody recorded. At every third commit without a record
it reminds the agent. When a turn ends with commits or many edits unrecorded, or
with a State the service said is behind, it asks the agent, once, to settle that
first. It needs Python 3 and nothing else: no token and no connection.

Copy the file to a folder of yours, such as `~/.config/hippocampus/`, and add it
to the hooks you already have:

- **Claude Code**, in `~/.claude/settings.json`:

  ```json
  {
    "hooks": {
      "PostToolUse": [
        {
          "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__hippocampus__.*",
          "hooks": [
            {
              "type": "command",
              "command": "python3 \"$HOME/.config/hippocampus/follow.py\"",
              "timeout": 5
            }
          ]
        }
      ],
      "Stop": [
        {
          "hooks": [
            {
              "type": "command",
              "command": "python3 \"$HOME/.config/hippocampus/follow.py\"",
              "timeout": 5
            }
          ]
        }
      ]
    }
  }
  ```

- **Codex**, in `~/.codex/hooks.json`: the same block, with the matcher
  `Bash|apply_patch|mcp__hippocampus__.*`. Then open Codex and approve the hook
  in `/hooks`: it does not run until you do.

The matcher expects the server to be called `hippocampus` in the client. A
script that runs an agent and reads its last message can turn the hook off with
`HIPPOCAMPUS_HOOK=off`; `claude -p` is already left alone.
