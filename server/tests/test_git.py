"""Tests for the git backend: one commit per write, authored by the agent."""

import subprocess
from pathlib import Path

import pytest

from hippocampus_memory.domain.errors import StorageError
from hippocampus_memory.storage.git import CliGit, NullGit


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def repository(tmp_path: Path) -> Path:
    root = tmp_path / "base"
    root.mkdir()
    git(root, "init", "-q")
    return root


def test_a_base_outside_a_repository_commits_nothing_in_auto_mode(tmp_path: Path):
    backend = CliGit.open(tmp_path, mode="auto")

    assert isinstance(backend, NullGit)


def test_on_mode_requires_a_repository(tmp_path: Path):
    with pytest.raises(StorageError, match="not inside a git repository"):
        CliGit.open(tmp_path, mode="on")


def test_off_mode_never_commits(tmp_path: Path):
    assert isinstance(CliGit.open(repository(tmp_path), mode="off"), NullGit)


def test_a_commit_is_authored_by_the_agent_and_returns_its_identifier(tmp_path: Path):
    root = repository(tmp_path)
    note = root / "note.md"
    note.write_text("one\n", encoding="utf-8")
    backend = CliGit.open(root, mode="on")

    identifier = backend.commit([note], "append_entry: acme", "support-bot")

    assert identifier == git(root, "rev-parse", "--short=10", "HEAD")
    assert git(root, "log", "-1", "--format=%an <%ae> | %s") == (
        "support-bot <support-bot@agents.hippocampus> | append_entry: acme"
    )
    assert git(root, "status", "--porcelain") == ""


def test_a_commit_with_nothing_changed_returns_none(tmp_path: Path):
    root = repository(tmp_path)
    note = root / "note.md"
    note.write_text("one\n", encoding="utf-8")
    backend = CliGit.open(root, mode="on")
    backend.commit([note], "first", "support-bot")

    assert backend.commit([note], "again", "support-bot") is None
    assert git(root, "rev-list", "--count", "HEAD") == "1"


def test_only_the_paths_given_are_committed(tmp_path: Path):
    root = repository(tmp_path)
    mine, other = root / "mine.md", root / "other.md"
    mine.write_text("mine\n", encoding="utf-8")
    other.write_text("other\n", encoding="utf-8")
    backend = CliGit.open(root, mode="on")

    backend.commit([mine], "write_note: mine", "support-bot")

    assert git(root, "status", "--porcelain") == "?? other.md"


def test_a_removed_path_is_committed_as_a_removal(tmp_path: Path):
    root = repository(tmp_path)
    note = root / "note.md"
    note.write_text("one\n", encoding="utf-8")
    backend = CliGit.open(root, mode="on")
    backend.commit([note], "first", "support-bot")

    note.unlink()
    backend.commit([note], "write_note: moved", "atlas")

    assert git(root, "status", "--porcelain") == ""
    assert git(root, "ls-tree", "-r", "--name-only", "HEAD") == ""


def test_an_empty_list_of_paths_makes_no_commit(tmp_path: Path):
    assert CliGit.open(repository(tmp_path), mode="on").commit([], "nothing", "atlas") is None
