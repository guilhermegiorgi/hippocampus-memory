"""The command line of the service.

Five commands cover the life of a base::

    hippocampus init PATH       create the structure of a new base
    hippocampus token           print a new token for an agent
    hippocampus lint            check the base against its rules
    hippocampus reindex         rebuild the search index from the files
    hippocampus serve           serve the base over REST and MCP
    hippocampus backup ...      keep a copy of the base in a remote repository,
                                and bring the base back from it

Every command reads the same environment variables as the server; see
:mod:`hippocampus_memory.config`. Options given on the command line override
them.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .api.identity import new_token
from .backup import CONFLICT, ERROR, BackupSync
from .bootstrap import create_base
from .composition import build_backup, build_service, content_paths, restore_from_backup
from .config import ConfigurationError, Settings
from .domain.errors import HippocampusError, StorageError
from .storage.git import CliGit
from .storage.remote import (
    OUTSIDE_AUTHOR_ID,
    RemoteGit,
    has_credential,
    is_empty_folder,
    redact,
)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line. Returns the exit status."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        return args.handler(args)
    except (ConfigurationError, HippocampusError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        hint = getattr(exc, "hint", None)
        if hint:
            print(file=sys.stderr)
            print(hint, file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hippocampus",
        description="Long-term memory for AI agents: a Markdown base served over REST and MCP.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--log-level",
        default="info",
        help="log level (default: info, or HIPPOCAMPUS_LOG_LEVEL)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="create the structure of a new base")
    init.add_argument("path", nargs="?", default=".", help="folder of the base (default: current)")
    init.set_defaults(handler=_init)

    token = commands.add_parser("token", help="print a new token for an agent")
    token.set_defaults(handler=_token)

    lint = commands.add_parser("lint", help="check the base against its rules")
    _add_base(lint)
    lint.set_defaults(handler=_lint)

    reindex = commands.add_parser("reindex", help="rebuild the search index from the files")
    _add_base(reindex)
    reindex.set_defaults(handler=_reindex)

    serve = commands.add_parser("serve", help="serve the base over REST and MCP")
    _add_base(serve)
    serve.add_argument("--host", help="address to listen on (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, help="port to listen on (default: 8000)")
    serve.add_argument(
        "--no-auth",
        action="store_true",
        help="do not require tokens: for a local, single-user machine only",
    )
    serve.set_defaults(handler=_serve)

    backup = commands.add_parser("backup", help="keep a copy of the base in a remote repository")
    backup_commands = backup.add_subparsers(dest="backup_command", required=True)
    _add_base(backup)

    connect = backup_commands.add_parser(
        "connect", help="connect the base to a remote repository and push it"
    )
    connect.add_argument("remote", help="address of the repository, or owner/repository on GitHub")
    connect.add_argument("--branch", help="branch to push to (default: the current branch)")
    _add_base(connect)
    connect.set_defaults(handler=_backup_connect)

    sync = backup_commands.add_parser("sync", help="push the base to its remote repository now")
    _add_base(sync)
    sync.set_defaults(handler=_backup_sync)

    status = backup_commands.add_parser("status", help="tell how the backup stands")
    _add_base(status)
    status.set_defaults(handler=_backup_status)

    restore = backup_commands.add_parser(
        "restore", help="bring the base back from its remote into an empty folder"
    )
    _add_base(restore)
    restore.set_defaults(handler=_backup_restore)
    return parser


def _add_base(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--base", help="folder of the base (default: HIPPOCAMPUS_BASE, or the current folder)"
    )


def _settings(args: argparse.Namespace) -> Settings:
    """Read the settings from the environment and apply the command line options."""
    settings = Settings.from_env()
    if getattr(args, "base", None):
        settings = dataclasses.replace(settings, base_path=Path(args.base).expanduser())
    if getattr(args, "host", None):
        settings = dataclasses.replace(settings, host=args.host)
    if getattr(args, "port", None) is not None:
        settings = dataclasses.replace(settings, port=args.port)
    if getattr(args, "no_auth", False):
        settings = dataclasses.replace(settings, require_auth=False)
    return settings


def _init(args: argparse.Namespace) -> int:
    created = create_base(Path(args.path).expanduser())
    for path in created:
        print(f"created {path}")
    print(
        "Next: copy the guide (AGENTS.md) into the folder, fill in index.md,"
        " and declare the agents in an agents file."
    )
    return 0


def _token(args: argparse.Namespace) -> int:
    print(new_token())
    return 0


def _lint(args: argparse.Namespace) -> int:
    service, index = build_service(_settings(args))
    try:
        report = service.lint()
    finally:
        service.close()
        index.close()
    for issue in report["issues"]:
        place = issue.get("path", "?")
        line = f":{issue['line']}" if issue.get("line") is not None else ""
        level = f"  {issue['severity']}" if issue.get("severity") else ""
        print(f"{place}{line}  {issue['code']}{level}  {issue['message']}")
    summary = ", ".join(f"{code}: {total}" for code, total in sorted(report["summary"].items()))
    print(
        f"{report['notes_checked']} notes checked."
        + (f" Problems: {summary}." if summary else " No problems found.")
    )
    # A warning is reported but does not fail the check.
    return 1 if any(not issue.get("severity") for issue in report["issues"]) else 0


def _reindex(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if settings.index_path.exists():
        settings.index_path.unlink()
    service, index = build_service(settings)
    try:
        stats = service.stats()
    finally:
        service.close()
        index.close()
    print(f"Index rebuilt at {settings.index_path}: {stats['notes']} notes.")
    return 0


def _remote_address(argument: str) -> str:
    """Turn ``owner/repository`` into the address of that repository on GitHub."""
    parts = argument.split("/")
    if "://" in argument or ":" in argument or len(parts) != 2:
        return argument
    return f"https://github.com/{argument}.git"


def _print_status(status: dict[str, object]) -> int:
    """Print how a backup stands. Returns 1 when it needs attention."""
    print(f"state: {status['state']}")
    if status["remote"] is not None:
        print(f"remote: {status['remote']}")
        print(f"branch: {status['branch']}")
    print(f"commits not on the remote: {status['unpushed']}")
    if status["last_push_at"] is not None:
        print(f"last push: {status['last_push_at']}")
    if status["last_error"] is not None:
        print(f"last error: {status['last_error']}")
    return 1 if status["state"] in (ERROR, CONFLICT) else 0


def _backup_connect(args: argparse.Namespace) -> int:
    settings = _settings(args)
    address = _remote_address(args.remote)
    if has_credential(address):
        raise StorageError(
            "the remote address carries a user name or a password; give the address without"
            " them and set HIPPOCAMPUS_BACKUP_TOKEN instead"
        )
    root = settings.base_path.expanduser().resolve()
    if not root.is_dir():
        raise StorageError(f"the base folder does not exist: {root}")
    if not CliGit.is_repository(root):
        subprocess.run(["git", "init", "--quiet", str(root)], check=True)
        print(f"Created a git repository in {root}.")
    remote = RemoteGit.open(root, address, branch=args.branch, token=settings.backup_token)
    service, index = build_service(dataclasses.replace(settings, base_path=root))
    try:
        # The first push needs a commit: record the base as it is now.
        remote.commit_paths(
            content_paths(service.base), OUTSIDE_AUTHOR_ID, "the base when the backup was connected"
        )
        if remote.head() is None:
            raise StorageError(f"the base at {root} is empty: there is nothing to back up")
        sync = BackupSync(remote, lock=threading.RLock(), sweep=lambda: None, rescan=lambda: None)
        return _print_status(sync.run_once())
    finally:
        service.close()
        index.close()


def _backup_sync(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if settings.backup_remote is None:
        print(
            "No backup remote is configured. Connect one with:"
            " hippocampus backup connect OWNER/REPOSITORY"
        )
        return 1
    service, index = build_service(settings)
    try:
        sync = build_backup(settings, service)
        assert sync is not None  # a remote is configured
        return _print_status(sync.run_once())
    finally:
        service.close()
        index.close()


def _backup_status(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if settings.backup_remote is None:
        print("No backup remote is configured.")
        return 0
    service, index = build_service(settings)
    try:
        sync = build_backup(settings, service)
        assert sync is not None  # a remote is configured
        return _print_status(sync.status())
    finally:
        service.close()
        index.close()


def _backup_restore(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if settings.backup_remote is None:
        print("No backup remote is configured: set HIPPOCAMPUS_BACKUP_REMOTE.")
        return 1
    root = settings.base_path.expanduser()
    if not is_empty_folder(root):
        print(f"{root} already holds files; a base is brought back only into an empty folder.")
        return 0
    if restore_from_backup(dataclasses.replace(settings, base_path=root)):
        print(f"Brought the base back from {redact(settings.backup_remote)} into {root}.")
    else:
        print(f"The remote {redact(settings.backup_remote)} has nothing yet; {root} stays empty.")
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api.app import create_app

    settings = _settings(args)
    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        # One worker process keeps writes serialized and the search index consistent.
        workers=1,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
