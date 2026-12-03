"""Git as the history of a base.

Every accepted write becomes one commit authored by the agent that made it.
That gives the base three things at once: who wrote what, when, and the ability
to undo.

The git command line is used instead of a library, so the service has no
compiled dependency and behaves exactly like a person committing by hand.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from ..domain.errors import StorageError

logger = logging.getLogger(__name__)

#: Domain used for the e-mail of commits made by agents.
DEFAULT_EMAIL_DOMAIN = "agents.hippocampus"

_GIT_TIMEOUT_SECONDS = 30


class GitBackend(Protocol):
    """What the service needs from a history backend."""

    def commit(self, paths: Sequence[Path], message: str, author_id: str) -> str | None:
        """Record the changes to ``paths`` as one commit.

        Returns the commit identifier, or ``None`` when there was nothing to
        commit. ``author_id`` becomes the author of the commit.
        """
        ...  # pragma: no cover - protocol definition


class NullGit:
    """A backend that keeps no history, used when git is off or unavailable."""

    def commit(self, paths: Sequence[Path], message: str, author_id: str) -> str | None:
        """Do nothing and report that no commit was made."""
        return None


class CliGit:
    """A backend that commits with the ``git`` command line."""

    def __init__(self, base_root: Path, email_domain: str = DEFAULT_EMAIL_DOMAIN) -> None:
        self._root = base_root
        self._email_domain = email_domain

    @classmethod
    def open(
        cls, base_root: Path, mode: str = "auto", email_domain: str = DEFAULT_EMAIL_DOMAIN
    ) -> GitBackend:
        """Return a backend for the base at ``base_root``.

        ``mode`` is ``"auto"`` to commit when the base is inside a git
        repository and skip otherwise, ``"on"`` to require a repository, or
        ``"off"`` to never commit.
        """
        if mode == "off":
            return NullGit()
        if not cls.is_repository(base_root):
            if mode == "on":
                raise StorageError(
                    f'git mode is "on" but {base_root} is not inside a git repository'
                )
            logger.info("Base at %s is not in a git repository; commits are off.", base_root)
            return NullGit()
        return cls(base_root, email_domain)

    @staticmethod
    def is_repository(path: Path) -> bool:
        """Tell whether ``path`` is inside a git working tree."""
        try:
            result = subprocess.run(
                ["git", "-C", str(path), "rev-parse", "--git-dir"],
                capture_output=True,
                text=True,
                timeout=_GIT_TIMEOUT_SECONDS,
                env=_env(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0

    def commit(self, paths: Sequence[Path], message: str, author_id: str) -> str | None:
        """Commit the current content of ``paths`` as one commit.

        Only ``paths`` are committed, even when other changes are staged in the
        repository. The author is ``author_id``.
        """
        if not paths:
            return None
        relatives = sorted(
            {path.resolve().relative_to(self._root.resolve()).as_posix() for path in paths}
        )
        self._run(["add", "--", *relatives])
        staged = self._run(["diff", "--cached", "--quiet", "--", *relatives], check=False)
        if staged.returncode == 0:
            # Nothing changed for these paths: there is no commit to make.
            return None
        result = self._run(
            [
                "-c",
                f"user.name={author_id}",
                "-c",
                f"user.email={author_id}@{self._email_domain}",
                "commit",
                "--quiet",
                "--message",
                message,
                "--",
                *relatives,
            ],
            check=False,
        )
        if result.returncode != 0:
            output = f"{result.stdout}\n{result.stderr}"
            if "nothing to commit" in output or "no changes added" in output:
                return None
            raise StorageError(f"git commit failed: {result.stderr.strip()}")
        return self._run(["rev-parse", "--short=10", "HEAD"]).stdout.strip()

    def _run(self, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
        command = ["git", "-C", str(self._root), *args]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=_GIT_TIMEOUT_SECONDS,
                env=_env(),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StorageError(f"git {' '.join(args)} failed: {exc}") from exc
        if check and result.returncode != 0:
            raise StorageError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result


def _env() -> dict[str, str]:
    """Return the environment for a git command.

    Git answers in English whatever the language of the machine, so that its
    messages can be read, and it never waits for a user name or a password on a
    terminal that does not exist.
    """
    environment = dict(os.environ)
    environment["LC_ALL"] = "C"
    environment["LANG"] = "C"
    environment["GIT_TERMINAL_PROMPT"] = "0"
    return environment
