"""Tests for keeping a copy of the base in a remote repository."""

import asyncio
import base64
import dataclasses
import subprocess
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from conftest import OWNER_TOKEN, running_lifespan
from hippocampus_memory.api.app import create_app
from hippocampus_memory.backup import CONFLICT, ERROR, PENDING, SYNCED, BackupSync, no_backup
from hippocampus_memory.cli import _remote_address, main
from hippocampus_memory.composition import build_backup, build_service, restore_from_backup
from hippocampus_memory.config import ConfigurationError, Settings
from hippocampus_memory.domain.errors import StorageError
from hippocampus_memory.domain.identity import Agent
from hippocampus_memory.service import BrainService
from hippocampus_memory.storage.remote import (
    OUTSIDE_AUTHOR_ID,
    PushRejected,
    RemoteGit,
    clone_into,
    git_environment,
    redact,
)

pytestmark = pytest.mark.anyio


def git(folder: Path, *args: str) -> str:
    """Run a git command in ``folder`` and return what it prints."""
    result = subprocess.run(
        ["git", "-C", str(folder), *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def remote_folder(status: dict[str, object]) -> Path:
    """Return the folder of the remote repository a status refers to."""
    return Path(str(status["remote"]).removeprefix("file://"))


def remote_log(remote: Path) -> list[str]:
    """Return the commits of the remote branch that the base pushes to."""
    branch = git(remote, "symbolic-ref", "HEAD").removeprefix("refs/heads/")
    listing = subprocess.run(
        ["git", "-C", str(remote), "log", "--format=%an: %s", branch],
        capture_output=True,
        text=True,
    )
    return listing.stdout.splitlines() if listing.returncode == 0 else []


def commit_elsewhere(remote: Path, folder: Path, name: str, text: str) -> None:
    """Change the remote from another clone, as a person working on GitHub would."""
    if not folder.exists():
        subprocess.run(["git", "clone", "-q", str(remote), str(folder)], check=True)
    note = folder / "entities" / "orgs" / f"{name}.md"
    if note.exists():
        before = note.read_text(encoding="utf-8")
        note.write_text(before.replace("A client.", text), encoding="utf-8")
    else:
        note.write_text(
            f"---\nid: {name}\ntype: org\naliases: []\nauthor: atlas\n---\n"
            f"# {name.title()}\n\n{text}\n",
            encoding="utf-8",
        )
    git(folder, "add", "--all")
    git(
        folder,
        "-c",
        "user.name=atlas",
        "-c",
        "user.email=atlas@example.org",
        "commit",
        "--quiet",
        "--message",
        f"{name} changed elsewhere",
    )
    git(folder, "push", "--quiet", "origin", "HEAD")


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """An empty repository that plays the part of the one on GitHub."""
    path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(path)], check=True)
    return path


@pytest.fixture
def backup(settings: Settings, service: BrainService, remote: Path) -> Iterator[BackupSync]:
    """A sync wired to the service the way the application wires it, with no delay."""
    configured = dataclasses.replace(
        settings, backup_remote=remote.as_uri(), backup_delay=0, backup_retry=0.01
    )
    sync = build_backup(configured, service)
    assert sync is not None
    yield sync


def test_a_sync_pushes_what_the_service_committed(
    backup: BackupSync, service: BrainService, owner: Agent, base_root: Path
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")

    status = backup.run_once()

    assert status["state"] == SYNCED
    assert status["unpushed"] == 0
    assert status["attempts"] == 1
    assert status["last_push_at"] is not None
    # The last commit of the base is the one the service made for the write.
    assert status["last_commit"] == git(base_root, "rev-parse", "HEAD")
    # The index was written before the service started, so it is committed as a
    # change made outside the service. The log of the remote is newest first.
    assert remote_log(remote_folder(status)) == [
        f"{OUTSIDE_AUTHOR_ID}: changes made outside the service",
        "guilherme: write_note: acme",
    ]


def test_edits_made_by_hand_are_committed_before_the_push(
    backup: BackupSync, base_root: Path, remote: Path
):
    (base_root / "knowledge" / "facts").mkdir(parents=True)
    (base_root / "knowledge" / "facts" / "price.md").write_text(
        "---\nid: price\ntype: fact\naliases: []\nauthor: guilherme\nverified: 2026-12-03\n"
        "---\n# Price\n\nThe price is 10.\n",
        encoding="utf-8",
    )

    status = backup.run_once()

    assert status["state"] == SYNCED
    assert f"{OUTSIDE_AUTHOR_ID}: changes made outside the service" in remote_log(remote)


def test_a_sync_on_its_own_pushes_after_a_write(
    backup: BackupSync, service: BrainService, owner: Agent, remote: Path
):
    backup.start()
    try:
        service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
        deadline = time.monotonic() + 20
        status = backup.status()
        while time.monotonic() < deadline and status["state"] != SYNCED:
            time.sleep(0.02)
            status = backup.status()
        assert status["state"] == SYNCED, status
        assert status["attempts"] >= 2, "one sync for the start, one for the write"
        assert "guilherme: write_note: acme" in remote_log(remote)
    finally:
        backup.stop()


def test_stopping_pushes_what_is_still_waiting(
    backup: BackupSync, service: BrainService, owner: Agent, remote: Path
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    backup.request()

    backup.stop()

    assert backup.status()["state"] == SYNCED
    assert "guilherme: write_note: acme" in remote_log(remote)


def test_what_the_remote_has_and_the_base_lacks_is_merged(
    backup: BackupSync,
    service: BrainService,
    owner: Agent,
    remote: Path,
    tmp_path: Path,
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    backup.run_once()
    commit_elsewhere(remote, tmp_path / "elsewhere", "beta", "Added on GitHub.")
    service.write_note(owner, "gamma", "org", "# Gamma\n\nWritten here.")

    status = backup.run_once()

    assert status["state"] == SYNCED
    assert service.read_note("beta")["title"] == "Beta", "the note from the remote is in the base"
    log = remote_log(remote)
    assert log[0].startswith("hippocampus: Merge"), log
    assert "guilherme: write_note: gamma" in log


def test_the_base_follows_a_remote_that_moved_ahead(
    backup: BackupSync, service: BrainService, owner: Agent, remote: Path, tmp_path: Path
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    backup.run_once()
    commit_elsewhere(remote, tmp_path / "elsewhere", "beta", "Added on GitHub.")

    status = backup.run_once()

    assert status["state"] == SYNCED
    assert service.read_note("beta")["title"] == "Beta"
    assert git(service.base.root, "status", "--porcelain", "--untracked-files=no") == ""


def test_a_conflict_between_the_remote_and_the_base_is_reported_and_nothing_is_lost(
    backup: BackupSync,
    service: BrainService,
    owner: Agent,
    remote: Path,
    tmp_path: Path,
):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    backup.run_once()
    commit_elsewhere(remote, tmp_path / "elsewhere", "acme", "Changed on GitHub.")
    service.write_note(owner, "acme", "org", "# Acme\n\nChanged here.")

    status = backup.run_once()

    assert status["state"] == CONFLICT
    assert "same lines" in status["last_error"]
    assert git(service.base.root, "status", "--porcelain", "--untracked-files=no") == "", (
        "the base is as it was"
    )
    assert "Changed here." in service.read_note("acme")["body"]
    on_remote = git(tmp_path / "elsewhere", "show", "HEAD:entities/orgs/acme.md")
    assert "Changed on GitHub." in on_remote


def test_a_push_the_remote_refuses_is_tried_again(
    backup: BackupSync, monkeypatch: pytest.MonkeyPatch
):
    def refuse(self: RemoteGit, commit: str) -> None:
        raise PushRejected("main")

    monkeypatch.setattr(RemoteGit, "push", refuse)
    backup.request()

    status = backup.run_once()

    assert status["state"] == PENDING
    assert "changed while it was being pushed" in status["last_error"]


def test_a_remote_that_cannot_be_reached_is_an_error_the_status_explains(
    service: BrainService, tmp_path: Path
):
    gone = RemoteGit.open(service.base.root, (tmp_path / "does-not-exist.git").as_uri())

    status = BackupSync(
        gone, lock=service.lock, sweep=lambda: None, rescan=lambda: None, delay=0, retry=0.01
    ).run_once()

    assert status["state"] == ERROR
    assert "git fetch failed" in status["last_error"]


def test_the_base_has_to_be_the_root_of_its_own_repository(tmp_path: Path):
    project = tmp_path / "project"
    (project / "brain").mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", str(project)], check=True)

    with pytest.raises(StorageError, match="root of a git repository"):
        RemoteGit.open(project / "brain", "https://github.com/acme/brain.git")


def test_a_remote_address_never_carries_a_credential(base_root: Path):
    with pytest.raises(StorageError, match="HIPPOCAMPUS_BACKUP_TOKEN"):
        RemoteGit.open(base_root, "https://user:secret@github.com/acme/brain.git")


def test_the_token_travels_only_in_the_environment_of_git():
    environment = git_environment("a-token-0123456789", "https://github.com/acme/brain.git")

    secret = base64.b64encode(b"x-access-token:a-token-0123456789").decode("ascii")
    assert environment["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert environment["GIT_CONFIG_VALUE_0"] == f"Authorization: Basic {secret}"
    without = git_environment(None, "https://github.com/acme/brain.git")
    assert "GIT_CONFIG_COUNT" not in without
    assert redact("https://user:secret@github.com/acme/brain.git") == (
        "https://github.com/acme/brain.git"
    )
    with pytest.raises(StorageError, match="http or https"):
        git_environment("a-token-0123456789", "git@github.com:acme/brain.git")


def test_git_sends_the_token_to_the_host_of_the_remote(base_root: Path):
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name is the one the server calls
            seen.append(self.headers.get("Authorization"))
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        remote = RemoteGit.open(
            base_root,
            f"http://127.0.0.1:{server.server_port}/brain.git",
            token="a-token-0123456789",
        )
        with pytest.raises(StorageError):
            remote.fetch()
    finally:
        server.shutdown()

    expected = "Basic " + base64.b64encode(b"x-access-token:a-token-0123456789").decode("ascii")
    assert seen == [expected]
    config = (base_root / ".git" / "config").read_text(encoding="utf-8")
    assert "a-token" not in config, "the token never enters the repository"


async def test_the_backup_is_reported_over_rest(settings: Settings, remote: Path):
    from hippocampus_memory.api.app import create_app

    configured = dataclasses.replace(settings, backup_remote=remote.as_uri(), backup_delay=0)
    app = create_app(configured)
    async with running_lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            http.headers["Authorization"] = f"Bearer {OWNER_TOKEN}"
            await http.put("/v1/notes/acme", json={"type": "org", "body": "# Acme\n\nA client."})
            asked = await http.post("/v1/backup/sync")
            assert asked.status_code == 200
            assert asked.json()["state"] == SYNCED
            listed = await http.get("/v1/backup")
            assert listed.json()["unpushed"] == 0
            # The thread of the backup may be running an attempt of its own.
            deadline = time.monotonic() + 20
            while (await http.get("/health")).json()["backup"] != SYNCED:
                assert time.monotonic() < deadline, "the backup did not settle"
                await asyncio.sleep(0.02)
            refused = await http.post(
                "/v1/backup/sync",
                headers={"Authorization": "Bearer collaborator-token-0123456789"},
            )
            assert refused.status_code == 403


async def test_without_a_remote_the_backup_reports_that_it_is_off(client: httpx.AsyncClient):
    assert (await client.get("/v1/backup")).json() == no_backup()
    assert (await client.get("/health")).json()["backup"] == "off"
    asked = await client.post("/v1/backup/sync")
    assert asked.status_code == 400
    assert "HIPPOCAMPUS_BACKUP_REMOTE" in asked.json()["error"]["message"]


def test_the_remote_is_configured_from_the_environment():
    settings = Settings.from_env(
        {
            "HIPPOCAMPUS_AGENTS": '[{"agent": "guilherme", "role": "owner", "token": "t"}]',
            "HIPPOCAMPUS_BACKUP_REMOTE": "https://github.com/acme/brain.git",
            "HIPPOCAMPUS_BACKUP_TOKEN": "a-token-0123456789",
            "HIPPOCAMPUS_BACKUP_BRANCH": "main",
            "HIPPOCAMPUS_BACKUP_DELAY": "30",
            "HIPPOCAMPUS_BACKUP_RETRY": "60",
        }
    )
    assert settings.backup_remote == "https://github.com/acme/brain.git"
    assert settings.backup_token == "a-token-0123456789"
    assert settings.backup_branch == "main"
    assert (settings.backup_delay, settings.backup_retry) == (30.0, 60.0)
    settings.validate()
    with pytest.raises(ConfigurationError):
        dataclasses.replace(settings, git_mode="off").validate()
    with pytest.raises(ConfigurationError):
        Settings.from_env({"HIPPOCAMPUS_BACKUP_DELAY": "soon"})
    with pytest.raises(ConfigurationError):
        Settings.from_env({"HIPPOCAMPUS_BACKUP_RETRY": "-1"})


def test_an_address_given_as_owner_and_repository_means_github():
    assert _remote_address("acme/brain") == "https://github.com/acme/brain.git"
    assert _remote_address("https://gitlab.com/acme/brain.git") == (
        "https://gitlab.com/acme/brain.git"
    )
    assert _remote_address("git@github.com:acme/brain.git") == "git@github.com:acme/brain.git"


def test_the_command_line_connects_pushes_and_reports(
    tmp_path: Path, remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    root = tmp_path / "brain"
    root.mkdir()
    (root / "index.md").write_text("---\nid: index\ntype: index\n---\n# Brain\n", encoding="utf-8")
    for key in ("HIPPOCAMPUS_BASE", "HIPPOCAMPUS_BACKUP_REMOTE", "HIPPOCAMPUS_BACKUP_TOKEN"):
        monkeypatch.delenv(key, raising=False)

    assert main(["backup", "connect", str(remote), "--base", str(root)]) == 0

    assert f"state: {SYNCED}" in capsys.readouterr().out
    assert remote_log(remote) == [f"{OUTSIDE_AUTHOR_ID}: the base when the backup was connected"]
    monkeypatch.setenv("HIPPOCAMPUS_BASE", str(root))
    monkeypatch.setenv("HIPPOCAMPUS_BACKUP_REMOTE", remote.as_uri())
    assert main(["backup", "status"]) == 0
    assert "commits not on the remote: 0" in capsys.readouterr().out
    assert main(["backup", "sync"]) == 0
    assert main(["backup", "connect", "https://user:secret@github.com/acme/brain.git"]) == 1


def test_a_base_with_nothing_in_it_has_nothing_to_back_up(
    tmp_path: Path, remote: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    root = tmp_path / "empty"
    root.mkdir()
    monkeypatch.setenv("HIPPOCAMPUS_BASE", str(root))

    assert main(["backup", "connect", str(remote)]) == 1

    assert "nothing to back up" in capsys.readouterr().err


# -- Bringing a base back from its backup ------------------------------------------


@pytest.fixture
def backed_up(backup: BackupSync, service: BrainService, owner: Agent, remote: Path) -> Path:
    """A remote that holds a base with one note written through the service."""
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    assert backup.run_once()["state"] == SYNCED
    return remote


def test_an_empty_folder_is_filled_from_the_backup_and_the_backup_goes_on(
    backed_up: Path, settings: Settings, owner: Agent, tmp_path: Path
):
    root = tmp_path / "wiped" / "base"
    configured = dataclasses.replace(
        settings, base_path=root, backup_remote=backed_up.as_uri(), backup_delay=0
    )

    assert restore_from_backup(configured) is True

    assert (root / "index.md").is_file()
    service, index = build_service(configured, declared_agents=configured.load_agents().agents())
    try:
        assert service.read_note("acme")["title"] == "Acme"
        # The history came back too: notes cite commits as evidence.
        assert "guilherme: write_note: acme" in git(root, "log", "--format=%an: %s")
        sync = build_backup(configured, service)
        assert sync is not None
        service.write_note(owner, "beta", "org", "# Beta\n\nWritten after the restore.")
        status = sync.run_once()
    finally:
        service.close()
        index.close()
    assert status["state"] == SYNCED
    assert remote_log(backed_up)[0] == "guilherme: write_note: beta"


def test_a_remote_with_nothing_yet_leaves_the_folder_empty(remote: Path, tmp_path: Path):
    root = tmp_path / "fresh"

    assert clone_into(root, remote.as_uri()) is False

    assert root.is_dir() and not any(root.iterdir())


def test_a_folder_that_holds_anything_is_never_overwritten(backed_up: Path, tmp_path: Path):
    root = tmp_path / "someone-elses"
    root.mkdir()
    (root / "draft.md").write_text("mine", encoding="utf-8")

    with pytest.raises(StorageError, match="not empty"):
        clone_into(root, backed_up.as_uri())
    assert [path.name for path in root.iterdir()] == ["draft.md"]


def test_nothing_is_restored_without_a_remote_or_into_a_base_that_exists(
    backed_up: Path, settings: Settings, tmp_path: Path
):
    empty = tmp_path / "nothing-here"
    assert restore_from_backup(dataclasses.replace(settings, base_path=empty)) is False
    assert not empty.exists()
    configured = dataclasses.replace(settings, backup_remote=backed_up.as_uri())
    assert restore_from_backup(configured) is False, "the base of the fixture is not empty"


def test_a_remote_that_cannot_be_reached_stops_the_restore(settings: Settings, tmp_path: Path):
    configured = dataclasses.replace(
        settings,
        base_path=tmp_path / "fresh",
        backup_remote=(tmp_path / "missing.git").as_uri(),
    )

    with pytest.raises(StorageError, match="could not read the backup remote"):
        restore_from_backup(configured)


def test_the_service_starts_on_the_base_it_brought_back(
    backed_up: Path, settings: Settings, tmp_path: Path
):
    root = tmp_path / "new-machine"
    configured = dataclasses.replace(settings, base_path=root, backup_remote=backed_up.as_uri())

    app = create_app(configured)
    try:
        assert app.state.service.read_note("acme")["title"] == "Acme"
    finally:
        app.state.service.close()


def test_the_command_line_brings_the_base_back(
    backed_up: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    root = tmp_path / "restored"
    for key in ("HIPPOCAMPUS_BACKUP_TOKEN", "HIPPOCAMPUS_BACKUP_BRANCH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HIPPOCAMPUS_BASE", str(root))
    monkeypatch.delenv("HIPPOCAMPUS_BACKUP_REMOTE", raising=False)

    assert main(["backup", "restore"]) == 1
    assert "No backup remote" in capsys.readouterr().out

    monkeypatch.setenv("HIPPOCAMPUS_BACKUP_REMOTE", backed_up.as_uri())
    assert main(["backup", "restore"]) == 0
    assert "Brought the base back" in capsys.readouterr().out
    assert (root / "index.md").is_file()

    assert main(["backup", "restore"]) == 0, "a base that exists is left as it is"
    assert "already holds files" in capsys.readouterr().out


def test_a_remote_whose_head_names_a_missing_branch_still_gives_its_only_branch(tmp_path: Path):
    remote = tmp_path / "odd.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    git(remote, "symbolic-ref", "HEAD", "refs/heads/nothing-here")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "--quiet", "--initial-branch", "main")
    (seed / "index.md").write_text("---\nid: index\ntype: index\n---\n# Brain\n", encoding="utf-8")
    git(seed, "add", "--all")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "seed")
    git(seed, "push", "--quiet", str(remote), "main")
    root = tmp_path / "restored"

    assert clone_into(root, remote.as_uri()) is True

    assert (root / "index.md").is_file()
    assert git(root, "symbolic-ref", "--short", "HEAD") == "main"


def test_a_remote_with_several_branches_and_no_head_asks_which_one(tmp_path: Path):
    remote = tmp_path / "two.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(remote)], check=True)
    git(remote, "symbolic-ref", "HEAD", "refs/heads/nothing-here")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "--quiet", "--initial-branch", "main")
    (seed / "index.md").write_text("# Brain\n", encoding="utf-8")
    git(seed, "add", "--all")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "seed")
    git(seed, "push", "--quiet", str(remote), "main", "main:other")
    root = tmp_path / "restored"

    with pytest.raises(StorageError, match="HIPPOCAMPUS_BACKUP_BRANCH"):
        clone_into(root, remote.as_uri())
    assert clone_into(root, remote.as_uri(), branch="other") is True


def test_a_clone_cut_short_leaves_the_base_folder_empty_for_the_next_start(
    backed_up: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import hippocampus_memory.storage.remote as remote_module

    real_run_git = remote_module.run_git

    def cut_short(root: Path, args: list[str], *rest: object, **options: object):
        if args and args[0] == "clone":
            # Half a repository, then the clone dies, as on a timeout.
            (Path(root) / ".git").mkdir()
            raise StorageError("git clone failed: timed out")
        return real_run_git(root, args, *rest, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(remote_module, "run_git", cut_short)
    root = tmp_path / "data" / "base"

    with pytest.raises(StorageError, match="timed out"):
        clone_into(root, backed_up.as_uri())

    assert root.is_dir() and not any(root.iterdir()), "nothing half done is left in the base"
    assert [path.name for path in root.parent.iterdir()] == ["base"], "the staging folder is gone"
    monkeypatch.setattr(remote_module, "run_git", real_run_git)
    assert clone_into(root, backed_up.as_uri()) is True, "the next start brings the base back"


def test_a_move_cut_short_leaves_the_base_folder_empty(
    backed_up: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import hippocampus_memory.storage.remote as remote_module

    real_move = remote_module.shutil.move
    moved: list[str] = []

    def move_once(source: str, destination: str) -> str:
        if moved:
            raise OSError("disk full")
        moved.append(source)
        return real_move(source, destination)

    monkeypatch.setattr(remote_module.shutil, "move", move_once)
    root = tmp_path / "data" / "base"

    with pytest.raises(OSError, match="disk full"):
        clone_into(root, backed_up.as_uri())

    assert moved, "one entry was moved before the failure"
    assert root.is_dir() and not any(root.iterdir())


def test_the_restore_sends_the_token_to_the_host_of_the_remote(tmp_path: Path):
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name is the one the server calls
            seen.append(self.headers.get("Authorization"))
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = tmp_path / "base"
    try:
        with pytest.raises(StorageError, match="could not read the backup remote") as raised:
            clone_into(
                root,
                f"http://127.0.0.1:{server.server_port}/brain.git",
                token="a-token-0123456789",
            )
    finally:
        server.shutdown()

    expected = "Basic " + base64.b64encode(b"x-access-token:a-token-0123456789").decode("ascii")
    assert seen == [expected]
    assert "a-token" not in str(raised.value), "the token never appears in a message"
    assert not any(root.iterdir())
