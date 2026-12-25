#!/usr/bin/env python3
"""A hook for Claude Code and Codex: work that nobody recorded does not end in silence.

An agent is told to record as it goes, and forgets. This hook counts what it
did since its last record in the Hippocampus, and speaks at two moments:

- **After a tool** (``PostToolUse``): at every third commit without a record, it
  adds a short reminder to the context. Nothing is interrupted.
- **At the end of a turn** (``Stop``): when there are commits, or many edits,
  without a record, or when the service answered a write saying that the State of
  a workstream is behind, it asks the agent, once, to settle it before stopping.

It reads only what the client sends on standard input. It opens no connection,
needs no token, and keeps one small file of counters per session. Any problem
makes it say nothing: a reminder is never worth a broken session.

Settings, all optional, from the environment:

``HIPPOCAMPUS_HOOK``          ``off`` turns it off, as for a script that runs an agent.
``HIPPOCAMPUS_HOOK_EDITS``    Edits without a record, and without a commit, that count as
                              work worth recording. Default: 10.
``HIPPOCAMPUS_HOOK_DIR``      Folder of the counters. Default: ``~/.cache/hippocampus/hooks``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

#: Commits without a record between one reminder and the next.
COMMITS = 3

#: Days the counters of a session are kept.
KEEP_DAYS = 14

#: A ``git commit`` being run, and not one being talked about.
COMMIT = re.compile(
    r"(?:^|[;&|(\n])[ \t]*(?:\w+=\S*[ \t]+)*git"
    r"(?:[ \t]+-[cC][ \t]+(?:[^\s\"']|\"[^\"\n]*\"|'[^'\n]*')+|[ \t]+--[\w-]+(?:=\S+)?)*"
    r"[ \t]+commit(?![\w-])(?![^\n;&|]*--dry-run)"
)

EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}
RECORDS = {
    "append_entry",
    "create_task",
    "handoff_task",
    "update_state",
    "update_task",
    "write_note",
}

#: Kinds of background work whose end wakes the session up again.
WAITING = {"subagent", "workflow", "teammate", "monitor"}

RECORD = (
    "Record now what was delivered or decided: append_entry on the workstream, or update_task."
    " If where the work stands changed, move the State of the workstream too, with"
    " update_state when you have that tool; if a decision changed tasks, update or close them."
)


def answers(value: object) -> list[dict]:
    """Return the answers of the service found in the response of a tool."""
    if isinstance(value, str):
        if not value.lstrip().startswith("{"):
            return []
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if isinstance(value, dict):
        if value.get("isError"):
            return []
        if "commit" in value:
            return [value]
        value = list(value.values())
    if isinstance(value, list):
        return [answer for item in value for answer in answers(item)]
    return []


def after_tool(event: dict, seen: dict) -> dict | None:
    """Count the work of a tool call, and remind when commits pile up."""
    name = str(event.get("tool_name") or "")
    given = event.get("tool_input")
    given = given if isinstance(given, dict) else {}
    if "hippocampus" in name.lower():
        operation = name.rsplit("__", 1)[-1]
        found = answers(event.get("tool_response"))
        if operation not in RECORDS or not found:
            return None
        seen["commits"] = seen["edits"] = 0
        for answer in found:
            for item in answer.get("follow_up") or []:
                if isinstance(item, dict) and item.get("kind") == "state-behind":
                    seen["behind"][str(item.get("id"))] = str(item.get("message") or "")
        if operation == "update_state":
            seen["behind"].pop(str(given.get("workstream_id")), None)
        return None
    if name in EDITS:
        path = str(given.get("file_path") or given.get("notebook_path") or "")
        if not path.startswith((tempfile.gettempdir(), "/tmp/")):
            seen["edits"] += 1
        return None
    if name != "Bash" or not COMMIT.search(str(given.get("command") or "")):
        return None
    seen["commits"] += 1
    if seen["commits"] % COMMITS:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": f"Hippocampus: {seen['commits']} commits since the last record"
            f" of this session. {RECORD}",
        }
    }


def at_stop(event: dict, seen: dict) -> dict | None:
    """Ask, once, for what the turn left behind."""
    if event.get("stop_hook_active"):
        return None
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "sdk-cli":
        # `claude -p`: a script reads the last message, and another turn would replace it.
        return None
    tasks = event.get("background_tasks")
    if isinstance(tasks, list) and any(
        isinstance(task, dict) and task.get("type") in WAITING for task in tasks
    ):
        return None
    asked = []
    if seen["commits"] or seen["edits"] >= int(os.environ.get("HIPPOCAMPUS_HOOK_EDITS") or 10):
        parts = [
            f"{seen[key]} {word}{'s' if seen[key] != 1 else ''}"
            for key, word in (("commits", "commit"), ("edits", "file edit"))
            if seen[key]
        ]
        asked.append(f"{' and '.join(parts)} since the last record of this session. {RECORD}")
    for workstream, message in seen["behind"].items():
        asked.append(f"Workstream {workstream}: {message}.")
    if not asked:
        return None
    # Asked once. An agent that finds nothing worth recording is not asked again
    # for the same work.
    seen.update(commits=0, edits=0, behind={})
    return {
        "decision": "block",
        "reason": "Hippocampus: "
        + "\n".join(asked)
        + "\nLeave out what has no value after this session, and never write a secret. If this"
        " is already recorded, or the Hippocampus tools are not available here, there is"
        " nothing to do. Then give the user your final answer again, complete, with one line"
        " on what you recorded: they may see only the last message.",
    }


def main() -> None:
    if os.environ.get("HIPPOCAMPUS_HOOK", "").lower() == "off":
        return
    event = json.load(sys.stdin)
    session = re.sub(r"[^\w-]", "", str(event.get("session_id") or ""))
    handle = {"PostToolUse": after_tool, "Stop": at_stop}.get(str(event.get("hook_event_name")))
    if not session or handle is None:
        return
    folder = Path(
        os.environ.get("HIPPOCAMPUS_HOOK_DIR") or Path.home() / ".cache" / "hippocampus" / "hooks"
    )
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{session}.json", "a+", encoding="utf-8") as file:
        # Tools may finish at the same time, and each one runs this hook.
        with contextlib.suppress(ImportError, OSError):
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX)
        file.seek(0)
        try:
            kept = json.loads(file.read())
        except ValueError:
            kept = {}
        seen = {
            "commits": int(kept.get("commits") or 0),
            "edits": int(kept.get("edits") or 0),
            "behind": dict(kept.get("behind") or {}),
        }
        said = handle(event, seen)
        file.seek(0)
        file.truncate()
        file.write(json.dumps(seen))
    if handle is at_stop:
        for old in folder.glob("*.json"):
            with contextlib.suppress(OSError):
                if time.time() - old.stat().st_mtime > KEEP_DAYS * 86400:
                    old.unlink()
    if said is not None:
        print(json.dumps(said))


if __name__ == "__main__":
    # Whatever goes wrong here, the session goes on as if there were no hook.
    with contextlib.suppress(Exception):
        main()
