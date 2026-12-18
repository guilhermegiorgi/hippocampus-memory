---
title: Getting started
parent: English
nav_order: 1
---

# Your first Hippocampus memory

[Leia em português](primeiros-passos.md)

You can start on your own computer with the Codex CLI or Claude Code you
already use. Your memory lives in a folder you own. To save and retrieve
your first note, open the agent in that folder.

## 1. Start with a folder

1. On GitHub, select **Code → Download ZIP** and extract the archive.
2. Copy the `starter` folder to Documents and name the copy **My Memory**.
   It should contain `AGENTS.md`, `CLAUDE.md`, and `index.md`.
3. Open a terminal in that folder and run **one** of the following
   commands for the agent you already use:

   | Agent | Command |
   | --- | --- |
   | Codex CLI | `codex` |
   | Claude Code | `claude` |

4. Send the following prompt, substituting a real preference of your own:

   > Read AGENTS.md and index.md in this folder. Save this preference in
   > my memory: I prefer to review my tasks on Friday mornings. Then
   > show me the path to the note you created.

5. Open the note in your file manager. Start a **new session in the same
   folder** and ask:

   > Read the memory in this folder. On which day do I prefer to review
   > my tasks? Cite the note you found.

The note is a Markdown file, so it stays available between sessions. Codex
reads `AGENTS.md` and Claude Code imports the same guide through `CLAUDE.md`.
You can switch clients by opening the same folder. Your agent can still use
its AI service to process the text you ask it to read.

- To name the base or set your time zone, edit `index.md` or give your agent
  the values to enter.
- To pick up a previous task from another project, give the agent the path
  to your memory folder and approve access if the client asks.

## 2. Connect over MCP when you need it

MCP lets you search the memory and use operations such as task management
from another project while the local server runs. Point the server at the
same folder you used in step 1.

The commands use Bash on Linux, macOS, or Windows with WSL. On WSL, run
the server and agent in the same environment. Install Python 3.11 or
later and [uv](https://docs.astral.sh/uv/).

### Terminal 1 · Start the server

This example uses `~/Downloads/hippocampus-memory-main` for the extracted
code and `~/Documents/My Memory` for your personal memory. Adjust both
paths for your computer.

```bash
hippo_source="$HOME/Downloads/hippocampus-memory-main"
export HIPPOCAMPUS_BASE="$HOME/Documents/My Memory"

hippo_config="$HOME/.config/hippocampus-local"
mkdir -p -m 700 "$hippo_config"
export HIPPOCAMPUS_AGENTS_FILE="$hippo_config/agents.json"
export HIPPOCAMPUS_REQUIRE_AUTH=true
export HIPPOCAMPUS_HOST=127.0.0.1

if [ ! -e "$HIPPOCAMPUS_AGENTS_FILE" ]; then
  hippo_token="$(uv run --project "$hippo_source/server" --frozen hippocampus token)" &&
    (umask 077; printf '[{"agent":"local-owner","role":"owner","token":"%s"}]\n' \
      "$hippo_token" > "$HIPPOCAMPUS_AGENTS_FILE")
  unset hippo_token
fi

uv run --project "$hippo_source/server" --frozen hippocampus serve
```

The first run installs dependencies. Leave that terminal open and visit
[`http://127.0.0.1:8000/health`](http://127.0.0.1:8000/health) in your
browser to check that the server is running. Press **Ctrl+C** in that
terminal to stop the server.

### Terminal 2 · Connect your agent

Load the credential from the local file. Repeat this block in each new
terminal before opening your agent. The value stays out of your command
history and the memory files.

```bash
HIPPOCAMPUS_LOCAL_TOKEN="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))[0]["token"])' \
  "$HOME/.config/hippocampus-local/agents.json")"
export HIPPOCAMPUS_LOCAL_TOKEN
```

**Codex CLI.** Register the server once. The command stores the variable
name in the Codex configuration.

```bash
codex mcp add hippocampus-local --url http://127.0.0.1:8000/mcp \
  --bearer-token-env-var HIPPOCAMPUS_LOCAL_TOKEN
codex mcp get hippocampus-local
codex
```

**Claude Code.** In the project folder where you want to access the
memory, create `.mcp.json` with the content below. If that file already
exists, add the `hippocampus-local` entry inside `mcpServers`. Launch Claude
Code from the terminal where you loaded the variable and approve the
local connection if prompted.

```json
{
  "mcpServers": {
    "hippocampus-local": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer ${HIPPOCAMPUS_LOCAL_TOKEN}"
      }
    }
  }
}
```

In either client, open `/mcp` to check the connection. Then ask:

> Use the hippocampus-local MCP server to find my task review preference.
> Tell me which note you read.

If the client lists the server but cannot connect, check `/health`,
confirm that the MCP URL ends in `/mcp`, and launch a new session from
the terminal that loaded the variable. A `401` response indicates a
missing or invalid credential.

If your base contains a project or workstream note, try **“Where did we
leave off on this project? Use Hippocampus and cite the notes.”** The
project context lists recent workstream states, unfinished tasks and
decisions, with links to the original notes.

## 3. Move the same memory to a server

When you want access from other devices or while your computer is off,
move the folder to a machine that stays online.

1. Close sessions that write to the base and make a copy of the folder.
   If the base already uses Git, include the hidden `.git` directory
   to preserve its history.
2. Install Hippocampus on the destination using the
   [deployment guide](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md#deploying-on-a-server). For
   Docker, put the copy in `/data/base` on the persistent volume. Keep
   authentication enabled and store credentials outside the base.
3. Set up an HTTPS address for remote access. Change the client URL to
   your new `https://your-domain/mcp` endpoint and use a credential from
   the new installation. For hosted connectors that require OAuth, follow
   the [OAuth setup guide](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md#connecting-a-hosted-mcp-client-oauth).
4. Find your first preference again over the remote MCP connection. After
   you verify the note, send new writes to the server and keep your local
   copy as a migration backup.

If you already used tasks on the local server, they travel with the
notes. Inboxes, registered agents, OAuth state, and ingested documents
have their own stores. See the [server reference](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md)
if those stores are part of the installation you want to move.

Client references:
[Codex and AGENTS.md](https://developers.openai.com/codex/guides/agents-md),
[Codex MCP](https://developers.openai.com/codex/mcp),
[Claude Code memory](https://code.claude.com/docs/en/memory),
[Claude Code MCP](https://code.claude.com/docs/en/mcp).
