"""Tests for creating a base and for the command line."""

import datetime as dt
from pathlib import Path

import pytest

from hippocampus_memory.bootstrap import create_base
from hippocampus_memory.cli import main

GUIDE_FOLDERS = {
    "entities/people",
    "entities/orgs",
    "entities/projects",
    "entities/tools",
    "knowledge/facts",
    "knowledge/decisions",
    "knowledge/procedures",
    "knowledge/preferences",
    "workstreams/active",
    "workstreams/completed",
    "workstreams/someday",
    "workstreams/tasks",
    "timeline/daily",
    "comms/chat",
}


def test_a_new_base_gets_the_structure_of_the_guide(tmp_path: Path):
    root = tmp_path / "brain"

    created = create_base(root, today=dt.date(2026, 12, 3))

    assert {path.relative_to(root).as_posix() for path in created if path.is_dir()} == GUIDE_FOLDERS
    assert all((root / folder / ".gitkeep").is_file() for folder in GUIDE_FOLDERS)
    assert not (root / "workstreams/cases").exists(), "created with the first case"
    assert not (root / "timeline/monthly").exists(), "created with the first monthly note"


def test_a_new_base_gets_an_index_to_configure_and_a_gitignore(tmp_path: Path):
    root = tmp_path / "base"

    create_base(root, today=dt.date(2026, 12, 3))

    index = (root / "index.md").read_text(encoding="utf-8")
    assert index.startswith("---\nid: index\ntype: index\n")
    assert "created on 2026-12-03" in index
    assert "must not be filled in by inference" in index
    assert ".hippocampus/" in (root / ".gitignore").read_text(encoding="utf-8")


def test_nothing_that_already_exists_is_changed(tmp_path: Path):
    root = tmp_path / "base"
    create_base(root)
    (root / "index.md").write_text("---\ntype: index\n---\n# My base\n", encoding="utf-8")
    (root / ".gitignore").write_text("notes-private/\n", encoding="utf-8")

    created = create_base(root)

    assert created == [root / ".gitignore"], "only the ignore file needed the new line"
    assert (root / "index.md").read_text(encoding="utf-8") == "---\ntype: index\n---\n# My base\n"
    assert (root / ".gitignore").read_text(encoding="utf-8") == (
        "notes-private/\n# Files rebuilt by the memory service\n.hippocampus/\n"
    )


def test_the_command_line_creates_a_base_and_checks_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("HIPPOCAMPUS_BASE", raising=False)
    base = tmp_path / "brain"

    assert main(["--log-level", "warning", "init", str(base)]) == 0
    assert "created" in capsys.readouterr().out
    assert (base / "index.md").is_file()

    assert main(["--log-level", "warning", "lint", "--base", str(base)]) == 0
    assert "No problems found." in capsys.readouterr().out

    (base / "knowledge/facts").joinpath("old.md").write_text("# No header\n", encoding="utf-8")
    assert main(["--log-level", "warning", "lint", "--base", str(base)]) == 1
    output = capsys.readouterr().out
    assert "knowledge/facts/old.md  format  missing frontmatter" in output
    assert "Problems:" in output


def test_the_command_line_rebuilds_the_search_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    base = tmp_path / "brain"
    main(["--log-level", "warning", "init", str(base)])

    assert main(["--log-level", "warning", "reindex", "--base", str(base)]) == 0
    assert "Index rebuilt" in capsys.readouterr().out
    assert (base / ".hippocampus/index.sqlite3").is_file()


def test_the_command_line_generates_a_token(capsys: pytest.CaptureFixture[str]):
    from hippocampus_memory.api.identity import new_token

    assert main(["--log-level", "warning", "token"]) == 0
    first = capsys.readouterr().out.strip()

    assert len(first) >= 32 and first != new_token()


def test_a_configuration_problem_is_reported_and_fails_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    for name in ("HIPPOCAMPUS_AGENTS", "HIPPOCAMPUS_AGENTS_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HIPPOCAMPUS_BASE", str(tmp_path / "absent"))

    assert main(["--log-level", "warning", "lint"]) == 1

    assert "does not exist" in capsys.readouterr().err


def test_the_version_is_printed(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])

    assert exc.value.code == 0
    assert capsys.readouterr().out.startswith("hippocampus ")
