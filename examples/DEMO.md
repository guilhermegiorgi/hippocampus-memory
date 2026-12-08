# Interoperability demo runbook

Show the same task passing from Claude Code to Gemini over OAuth and then to
a local Python client. Use only the fictional [Aster Freight base](base/).
The local rehearsal in the [quickstart](../README.md#5-minute-quickstart)
runs the first and last steps over MCP with two bearer identities.

## Prepare a disposable HTTPS instance

Use the [server deployment instructions](../server/README.md) with a fresh
data volume and an HTTPS origin that the Gemini connector can reach. Disable
Git backup for the demo by leaving `HIPPOCAMPUS_BACKUP_REMOTE` unset.

1. Copy `examples/base/` into `/data/base` and copy the repository's
   `AGENTS.md` into that base. Initialize Git there and make one seed
   commit as described in the local [handoff script](handoff.sh).
   The container user needs write access to the data volume.
2. Configure three separate agents in `/data/agents.yml`. Use `ops-agent`
   with role `owner`, and `qa-agent` and `local-agent` with role
   `collaborator`. Generate each token with `hippocampus token` and store
   it privately. Keep authentication on and set `HIPPOCAMPUS_PUBLIC_URL`
   to the HTTPS origin, without `/mcp`.
3. Connect Claude Code to the origin's `/mcp` endpoint over HTTP transport
   using the bearer credential for `ops-agent`. Connect a Gemini client
   that supports remote OAuth MCP to the same endpoint. In the Hippocampus
   consent page, authorize Gemini with the `qa-agent` credential. If the
   connector asks for its own client ID and secret, use the registration
   steps in the [server OAuth guide](../server/README.md#connecting-a-hosted-mcp-client-oauth).
4. Keep the `local-agent` bearer token available to the local client as the
   environment variable `HIPPOCAMPUS_DEMO_TOKEN`. With Python 3.11+ and uv
   installed, run the final command from the checkout root after Gemini
   hands off the task.

## 90-second walkthrough

| Time | Action | What to show |
| --- | --- | --- |
| 0–15 s | Open the example base and the `event-driven-dispatch` note. | The decision supersedes `batch-dispatch` and links to the kickoff conversation. |
| 15–35 s | In Claude Code, ask it to read `event-driven-dispatch`, mark `verify-dispatch` doing, and hand it to `qa-agent` with the next step “Check the A-17 fixture.” | The MCP handoff response names the two agents and records a commit. |
| 35–60 s | In Gemini, ask it to list open tasks assigned to `qa-agent`, read `dispatch-test-fixture`, append to `verify-dispatch` that the fictional fixture expects one confirmation, then hand the task to `local-agent` to verify the record. | Gemini sees Claude's handoff and writes as `qa-agent`. |
| 60–90 s | Run the command below, then inspect the base's Git log. | The final client sees the open task, reads the fixture and closes the task. Git shows the three agent identities. |

```sh
uv run --project server --frozen python examples/handoff.py \
  --finish-only "$HIPPOCAMPUS_DEMO_ORIGIN/mcp" --agent local-agent
```

Set `HIPPOCAMPUS_DEMO_ORIGIN` to the HTTPS origin before running the command.
In the instance, verify the audit trail with
`git -C /data/base log -5 --format='%h %an %s'`. The latest task update
should be attributed to `local-agent`, the middle entries to `qa-agent`,
and the initial update and handoff to `ops-agent`. Keep registration,
consent, and credential entry off-screen. Reset the demo by starting with a
fresh volume seeded from `examples/base/`.
