"""Run the fictional handoff, or finish it from an independent MCP client."""

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from urllib.request import urlopen

from fastmcp import Client

TASK_ID = "verify-dispatch"
# What `lint` reports only because time has passed.
AGE_CODES = {"state-behind", "task-idle"}


async def call(client, tool, **arguments):
    reply = await client.call_tool(tool, arguments)
    return json.loads(reply.content[0].text)


def wait_for_local_server():
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urlopen("http://127.0.0.1:8000/health", timeout=2):
                return
        except OSError:
            time.sleep(0.25)
    raise SystemExit("The example server did not become ready within 30 seconds.")


async def finish(url, token, agent_id):
    async with Client(url, auth=token) as client:
        listed = await call(client, "list_tasks", assignee=agent_id, status="open")
        if not any(task["id"] == TASK_ID for task in listed["tasks"]):
            raise SystemExit(f"No open {TASK_ID} task is assigned to {agent_id}.")

        fixture = await call(client, "read_note", note_id="dispatch-test-fixture")
        if "single confirmation for A-17" not in fixture["body"]:
            raise SystemExit("The fictional fixture does not contain the expected result.")
        closed = await call(
            client,
            "update_task",
            task_id=TASK_ID,
            status="done",
            note="Checked the fixture: duplicate arrivals expect one confirmation for A-17.",
        )
        print(f"{closed['task']['assignee']}: {TASK_ID} is {closed['task']['status']}.")
        return closed["commit"]


async def demo():
    wait_for_local_server()
    url = "http://127.0.0.1:8000/mcp"
    agents = {
        agent["agent"]: agent["token"]
        for agent in json.loads(Path("/data/agents.yml").read_text(encoding="utf-8"))
    }
    async with Client(url, auth=agents["ops-agent"]) as client:
        lint = await call(client, "lint")
        # The example is a snapshot with fixed dates, so its age is not a fault in it.
        faults = [issue for issue in lint["issues"] if issue["code"] not in AGE_CODES]
        if faults:
            raise SystemExit(f"Example base lint failed: {faults}")
        print(f"Example base: {lint['notes_checked']} records passed lint.")
        decision = await call(client, "read_note", note_id="event-driven-dispatch")
        print(f"ops-agent read: {decision['title']}")
        await call(client, "update_task", task_id=TASK_ID, status="doing")
        handed_off = await call(
            client,
            "handoff_task",
            task_id=TASK_ID,
            to="qa-agent",
            done="Reviewed the decision for the fictional dispatch pilot.",
            next="Check the A-17 duplicate-arrival fixture.",
        )
        print(f"{handed_off['handoff']['from']} handed {TASK_ID} to {handed_off['handoff']['to']}.")

    finished = await finish(url, agents["qa-agent"], "qa-agent")
    if not handed_off["commit"] or not finished:
        raise SystemExit("The handoff and completion must each produce a Git commit.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--finish-only", metavar="MCP_URL")
    parser.add_argument("--agent", default="qa-agent")
    args = parser.parse_args()
    if args.finish_only:
        asyncio.run(finish(args.finish_only, os.environ["HIPPOCAMPUS_DEMO_TOKEN"], args.agent))
    else:
        asyncio.run(demo())
