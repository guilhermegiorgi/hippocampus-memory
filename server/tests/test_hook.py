"""The hook of ``examples/hooks``: it asks for a record once, and never gets in the way."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[2] / "examples" / "hooks" / "follow.py"


@pytest.fixture
def hook(tmp_path):
    """Run the hook as a client does, with its counters in a folder of the test."""

    def run(event, given=None, response=None, tool=None, env=None, **extra):
        payload = {"session_id": "s1", "cwd": "/srv/demo", "hook_event_name": event, **extra}
        if tool:
            payload |= {"tool_name": tool, "tool_input": given or {}, "tool_response": response}
        done = subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=True,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(tmp_path),
                "HIPPOCAMPUS_HOOK_DIR": str(tmp_path / "hooks"),
                **(env or {}),
            },
        )
        assert done.stderr == ""
        return json.loads(done.stdout) if done.stdout else None

    return run


def commit(hook, command="git add -A && git commit -m 'Done'", **extra):
    done = {"stdout": "[main 1a2b3c4] Done"}
    return hook("PostToolUse", {"command": command}, done, "Bash", **extra)


def answer(follow_up=(), wrap="claude"):
    text = json.dumps({"path": "a.md", "commit": "abc", "follow_up": list(follow_up)})
    content = [{"type": "text", "text": text}]
    return content if wrap == "claude" else {"content": content, "isError": False}


BEHIND = {"kind": "state-behind", "id": "rollout", "title": "Rollout", "message": "It is behind"}


def test_a_turn_with_a_commit_and_no_record_is_asked_once(hook):
    assert commit(hook) is None

    asked = hook("Stop", stop_hook_active=False)
    assert asked["decision"] == "block"
    assert "1 commit since the last record" in asked["reason"]
    assert set(asked) == {"decision", "reason"}
    # The agent decides that nothing is worth it, and is left in peace.
    assert hook("Stop", stop_hook_active=True) is None
    assert hook("Stop", stop_hook_active=False) is None


@pytest.mark.parametrize("wrap", ["claude", "codex"])
def test_a_record_settles_what_was_done_before_it(hook, wrap):
    commit(hook)
    entry = {"target": "rollout", "text": "Done."}
    hook("PostToolUse", entry, answer(wrap=wrap), "mcp__hippocampus__append_entry")
    assert hook("Stop") is None


def test_reading_the_base_or_a_refused_write_is_not_a_record(hook):
    commit(hook)
    hook("PostToolUse", {}, answer(), "mcp__hippocampus__get_context")
    refused = {"content": [{"type": "text", "text": "invalid_content: …"}], "isError": True}
    hook("PostToolUse", {}, refused, "mcp__hippocampus__append_entry")
    hook("PostToolUse", {}, "not_found: …", "mcp__hippocampus__append_entry")
    assert hook("Stop")["decision"] == "block"


@pytest.mark.parametrize("wrap", ["claude", "codex"])
def test_a_state_the_service_says_is_behind_is_asked_for(hook, wrap):
    hook("PostToolUse", {}, answer([BEHIND], wrap), "mcp__hippocampus__append_entry")

    reason = hook("Stop")["reason"]
    assert "Workstream rollout: It is behind." in reason
    assert "since the last record" not in reason


def test_a_state_updated_in_the_turn_is_not_asked_for(hook):
    hook("PostToolUse", {}, answer([BEHIND]), "mcp__hippocampus__append_entry")
    hook(
        "PostToolUse",
        {"workstream_id": "rollout", "state": "Live."},
        answer(),
        "mcp__hippocampus__update_state",
    )
    assert hook("Stop") is None


def test_every_third_commit_without_a_record_is_a_reminder(hook):
    said = [commit(hook) for _ in range(6)]

    assert [bool(item) for item in said] == [False, False, True, False, False, True]
    output = said[2]["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUse"
    assert "3 commits" in output["additionalContext"]


@pytest.mark.parametrize(
    ("command", "counts"),
    [
        ("git commit -am x", True),
        ("cd api && git -C . commit -m x", True),
        ("git -c user.name='A B' commit -m x", True),
        ("GIT_AUTHOR_DATE=now git commit -m x", True),
        ("git add .\ngit commit -m x", True),
        ("git commit --dry-run", False),
        ("git log --grep commit", False),
        ("echo 'remember to git commit'", False),
        ("git commit-tree abc", False),
        ("git status", False),
    ],
)
def test_what_counts_as_a_commit(hook, command, counts):
    commit(hook, command)
    assert (hook("Stop") is not None) is counts


def test_many_edits_count_as_work_and_a_few_do_not(hook):
    for number in range(9):
        hook("PostToolUse", {"file_path": f"/srv/demo/{number}.py"}, {}, "Edit")
    hook("PostToolUse", {"file_path": "/tmp/draft.py"}, {}, "Write")
    assert hook("Stop") is None
    hook("PostToolUse", {"command": "*** Begin Patch"}, {}, "apply_patch")
    assert "10 file edits" in hook("Stop")["reason"]


def test_sessions_do_not_mix(hook):
    commit(hook)
    assert hook("Stop", session_id="s2") is None
    assert hook("Stop") is not None


def test_a_session_that_waits_or_that_a_script_runs_is_not_asked(hook):
    commit(hook)
    assert hook("Stop", env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}) is None
    assert hook("Stop", env={"HIPPOCAMPUS_HOOK": "off"}) is None
    assert hook("Stop", background_tasks=[{"type": "subagent", "status": "running"}]) is None
    # A server left running wakes nobody up, so the turn did end.
    assert hook("Stop", background_tasks=[{"type": "shell", "status": "running"}]) is not None


def test_a_problem_is_silent(hook, tmp_path):
    commit(hook)
    (tmp_path / "hooks" / "s1.json").write_text("{broken")
    assert hook("Stop") is None
    assert hook("Stop", session_id=None) is None
    assert hook("Unknown") is None
    for wrong in ("", "not json", "[]"):
        done = subprocess.run(
            [sys.executable, str(HOOK)], input=wrong, capture_output=True, text=True, check=False
        )
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
