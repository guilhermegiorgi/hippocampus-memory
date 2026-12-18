"""Git remotes: keeping a copy of the base in another repository.

Every write the service accepts is already a commit in the repository of the
base. This module sends those commits to a remote repository, such as a private
one on GitHub, and merges what the remote has that the base lacks. The base
then has a copy outside the machine, and it stays current without anyone's
attention.

A credential never touches the repository. The token is passed to git through
the environment of the git process only, as an HTTP header limited to the host
of the remote. It appears neither in the address of the remote, which is saved
in the repository, nor in a configuration file, nor in the arguments of a
process, which other users of the machine could read.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from ..domain.errors import StorageError
from .git import DEFAULT_EMAIL_DOMAIN

#: Name of the remote the base is pushed to.
REMOTE_NAME = "backup"

#: Author of the commits the backup makes by itself, such as a merge.
MERGE_AUTHOR_ID = "hippocampus"

#: Author of the commit that records changes made in the files by hand.
OUTSIDE_AUTHOR_ID = "local"

#: Message of the commit that records changes made in the files by hand.
OUTSIDE_MESSAGE = "changes made outside the service"

#: Domain used for the e-mail of the commits made by the backup.
EMAIL_DOMAIN = f"sync.{DEFAULT_EMAIL_DOMAIN}"

_GIT_TIMEOUT_SECONDS = 60

#: Longest a clone of the whole base may take, in seconds.
CLONE_TIMEOUT_SECONDS = 600


class MergeConflict(StorageError):
    """The remote and the base changed the same lines, and git cannot merge them.

    The repository is left as it was. Only a person can decide which version
    prevails; the backup tries again later, in case the conflict was resolved.
    """

    def __init__(self, branch: str) -> None:
        super().__init__(
            f"the remote branch {branch!r} and the base changed the same lines;"
            " the merge was abandoned and nothing was pushed. Resolve the conflict"
            " by hand, in the base or in the remote, and the next attempt will go on"
        )


class PushRejected(StorageError):
    """The remote received commits from somewhere else while the base was pushing.

    Nothing is lost: the next attempt merges them first.
    """

    def __init__(self, branch: str) -> None:
        super().__init__(
            f"the remote branch {branch!r} changed while it was being pushed to;"
            " the next attempt merges those changes first"
        )


@dataclass(frozen=True)
class Counts:
    """How the base and the remote branch stand in relation to each other."""

    #: Commits in the base that the remote branch does not have.
    ahead: int
    #: Commits in the remote branch that the base does not have.
    behind: int


def redact(url: str) -> str:
    """Return ``url`` without any user name or password it may carry."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or "@" not in parts.netloc:
        return url
    host = parts.hostname or ""
    if parts.port is not None:
        host += f":{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def has_credential(url: str) -> bool:
    """Tell whether ``url`` carries a user name or a password."""
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and "@" in parts.netloc


def git_environment(token: str | None, url: str) -> dict[str, str]:
    """Return the environment for a git command that talks to ``url``.

    With a token, the command carries an ``Authorization`` header for the host
    of ``url`` and for no other. The header is set through the environment of
    the process (``GIT_CONFIG_*``), which git reads as configuration.
    """
    environment = dict(os.environ)
    # Git answers in English whatever the language of the machine, so that its
    # messages can be read, and it never waits for a user name or a password on
    # a terminal that does not exist.
    environment["LC_ALL"] = "C"
    environment["LANG"] = "C"
    environment["GIT_TERMINAL_PROMPT"] = "0"
    if not token:
        return environment
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise StorageError(
            "a backup token is set, so the remote address has to be http or https;"
            " an address of another kind, such as ssh, uses the keys of the machine"
        )
    secret = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    environment["GIT_CONFIG_COUNT"] = "1"
    environment["GIT_CONFIG_KEY_0"] = f"http.{parts.scheme}://{parts.netloc}/.extraheader"
    environment["GIT_CONFIG_VALUE_0"] = f"Authorization: Basic {secret}"
    return environment


def run_git(
    root: Path,
    args: list[str],
    environment: dict[str, str],
    check: bool = True,
    *,
    timeout: float = _GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    """Run one git command in the repository at ``root``."""
    command = ["git", "-C", str(root), *args]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StorageError(f"git {' '.join(args)} failed: {exc}") from exc
    if check and result.returncode != 0:
        raise StorageError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def is_empty_folder(root: Path) -> bool:
    """Tell whether ``root`` is missing or holds nothing at all."""
    root = Path(root)
    return not root.exists() or (root.is_dir() and not any(root.iterdir()))


def clone_into(
    root: Path, url: str, *, branch: str | None = None, token: str | None = None
) -> bool:
    """Fill the empty folder ``root`` with a clone of the remote at ``url``.

    This is how a base comes back from its backup: on a new machine, or in a
    container whose disk was wiped. The remote keeps the name the backup uses,
    so the next sync goes on from the clone as if nothing had happened.

    Returns ``False``, and leaves the folder empty, when the remote has no
    commit on ``branch`` yet (a repository just created on GitHub): there is
    nothing to bring back, and the base is created as new. ``branch`` defaults
    to the branch the remote checks out, or to its only branch. Raises
    :class:`StorageError` when ``root`` holds anything, when the address
    carries a credential, when the remote cannot be reached, or when it has
    several branches and none is named.
    """
    if has_credential(url):
        raise StorageError(
            "the remote address carries a user name or a password; give the address"
            " without them and pass the token as HIPPOCAMPUS_BACKUP_TOKEN"
        )
    root = Path(root)
    if not is_empty_folder(root):
        raise StorageError(
            f"{root} is not empty; a base is brought back from its backup only into an"
            " empty folder, so that nothing in it is overwritten"
        )
    root.mkdir(parents=True, exist_ok=True)
    environment = git_environment(token, url)
    listing = run_git(root, ["ls-remote", "--symref", url], environment, check=False)
    if listing.returncode != 0:
        raise StorageError(
            "could not read the backup remote: "
            + (listing.stderr.strip() or listing.stdout.strip())
        )
    branches, checked_out = _remote_branches(listing.stdout)
    if branch is None:
        if checked_out in branches:
            branch = checked_out
        elif len(branches) == 1:
            branch = branches[0]
        elif branches:
            raise StorageError(
                "the backup remote has several branches and does not say which holds the"
                f" base ({', '.join(sorted(branches))}); name it in HIPPOCAMPUS_BACKUP_BRANCH"
            )
    if branch is None or branch not in branches:
        return False
    # The clone is made beside the base and moved in only once it is whole. A
    # clone cut short (a timeout, a killed container) then leaves the base
    # folder empty, and the next start tries again, instead of leaving half a
    # repository that would be taken for a base.
    staging = root.parent / f".{root.name}.restoring"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        run_git(
            staging,
            ["clone", "--quiet", "--origin", REMOTE_NAME, "--branch", branch, url, "."],
            environment,
            timeout=CLONE_TIMEOUT_SECONDS,
        )
        checked = run_git(
            staging, ["rev-parse", "--verify", "--quiet", "HEAD"], environment, check=False
        )
        if checked.returncode != 0:
            raise StorageError("the clone of the backup remote checked out nothing")
        for entry in staging.iterdir():
            shutil.move(str(entry), str(root / entry.name))
    except BaseException:
        # Whatever was moved already goes too: the base folder is left empty.
        for entry in root.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return True


def _remote_branches(listing: str) -> tuple[list[str], str | None]:
    """Read the output of ``git ls-remote --symref``.

    Returns the branches of the remote and the branch its ``HEAD`` names,
    which may be one that does not exist.
    """
    branches: list[str] = []
    checked_out: str | None = None
    for line in listing.splitlines():
        if line.startswith("ref: ") and line.endswith("\tHEAD"):
            target = line.removeprefix("ref: ").split("\t", 1)[0]
            checked_out = target.removeprefix("refs/heads/")
            continue
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            branches.append(parts[1].removeprefix("refs/heads/"))
    return branches, checked_out


class RemoteGit:
    """The repository of the base, seen from its remote."""

    def __init__(self, root: Path, url: str, branch: str, token: str | None) -> None:
        self._root = Path(root)
        self._url = url
        self._branch = branch
        self._env = git_environment(token, url)

    @classmethod
    def open(
        cls, root: Path, url: str, *, branch: str | None = None, token: str | None = None
    ) -> RemoteGit:
        """Attach the repository at ``root`` to the remote at ``url``.

        The base has to be the root of its own repository: the remote then holds
        the base and nothing else, and it is never pushed to by accident as part
        of a larger project. The remote is created, or moved to ``url`` when it
        already exists. ``branch`` defaults to the branch checked out.
        """
        if has_credential(url):
            raise StorageError(
                "the remote address carries a user name or a password; give the address"
                " without them and pass the token as HIPPOCAMPUS_BACKUP_TOKEN"
            )
        root = Path(root).resolve()
        environment = git_environment(token, url)
        top = run_git(root, ["rev-parse", "--show-toplevel"], environment).stdout.strip()
        if not top or Path(top) != root:
            raise StorageError(
                f"{root} is not the root of a git repository. The backup pushes the base"
                " and nothing else, so the base needs a repository of its own:"
                ' run "git init" in it, or "hippocampus backup connect"'
            )
        if branch is None:
            result = run_git(
                root, ["symbolic-ref", "--quiet", "--short", "HEAD"], environment, check=False
            )
            if result.returncode != 0:
                raise StorageError(
                    "the repository of the base has no branch checked out;"
                    " check one out before turning the backup on"
                )
            branch = result.stdout.strip()
        name = REMOTE_NAME
        known = run_git(root, ["remote"], environment).stdout.split()
        for candidate in known:
            current = run_git(
                root, ["remote", "get-url", candidate], environment, check=False
            ).stdout.strip()
            if current == url:
                name = candidate
                break
        if name in known:
            run_git(root, ["remote", "set-url", name, url], environment)
        else:
            run_git(root, ["remote", "add", name, url], environment)
        return cls(root, url, branch, token)

    # -- What the backup asks of git --------------------------------------------

    @property
    def url(self) -> str:
        """The address of the remote."""
        return self._url

    @property
    def branch(self) -> str:
        """The branch of the remote that receives the base."""
        return self._branch

    def commit_paths(self, paths: Sequence[str], author_id: str, message: str) -> str | None:
        """Commit every change under ``paths`` as one commit.

        The files of a base can be edited by hand, and those edits would never
        reach the remote if only the writes of the service were pushed. Only
        ``paths`` are committed, so a change staged by someone else is left
        alone. Returns the commit, or ``None`` when nothing changed.
        """
        existing = [path for path in paths if (self._root / path).exists()]
        if not existing:
            return None
        self._run(["add", "--all", "--", *existing])
        staged = self._run(["diff", "--cached", "--quiet", "--", *existing], check=False)
        if staged.returncode == 0:
            # Nothing changed for these paths: there is no commit to make.
            return None
        result = self._run(
            [
                "-c",
                f"user.name={author_id}",
                "-c",
                f"user.email={author_id}@{EMAIL_DOMAIN}",
                "commit",
                "--quiet",
                "--message",
                message,
                "--",
                *existing,
            ],
            check=False,
        )
        if result.returncode != 0:
            raise StorageError(f"git commit failed: {result.stderr.strip()}")
        commit = self.head()
        assert commit is not None  # a commit was just made
        return commit

    def fetch(self) -> None:
        """Bring the state of the remote branch into the repository.

        A remote that cannot be reached is reported by git as an error, which
        leaves the repository as it was. A remote branch that does not exist
        yet is not an error: it is created by the first push.
        """
        result = self._run(["fetch", "--quiet", REMOTE_NAME, self._branch], check=False)
        if result.returncode != 0 and "find remote ref" not in result.stderr:
            raise StorageError(
                "git fetch failed: " + (result.stderr.strip() or result.stdout.strip())
            )

    def counts(self) -> Counts:
        """Compare the base with the remote branch. Call after :meth:`fetch`."""
        if not self._remote_exists():
            return Counts(self._count("HEAD"), 0)
        return Counts(
            self._count(f"{self._remote_ref()}..HEAD"), self._count(f"HEAD..{self._remote_ref()}")
        )

    def merge(self) -> bool:
        """Merge the remote branch into the base.

        Returns ``True`` when something was merged, and ``False`` when the base
        already had every commit of the remote. When the base is only behind,
        the merge is a fast-forward and creates no commit; when both sides
        moved, a merge commit keeps the history of each intact. History is never
        rewritten, because notes cite commits as evidence.

        Raises :class:`MergeConflict` when the same lines changed on both
        sides. Call inside the lock of the service, since it changes the files
        of the base.
        """
        if not self._remote_exists() or self.counts().behind == 0:
            return False
        result = self._run(
            [
                "-c",
                f"user.name={MERGE_AUTHOR_ID}",
                "-c",
                f"user.email={MERGE_AUTHOR_ID}@{EMAIL_DOMAIN}",
                "merge",
                "--quiet",
                "--no-edit",
                "--no-progress",
                self._remote_ref(),
            ],
            check=False,
        )
        if result.returncode == 0:
            return True
        # A merge left in progress means the same lines changed on both sides.
        conflicting = (
            self._run(["rev-parse", "--verify", "--quiet", "MERGE_HEAD"], check=False).returncode
            == 0
        )
        # Leave the repository as it was, whether or not a merge is in progress.
        self._run(["merge", "--abort"], check=False)
        if conflicting:
            raise MergeConflict(self._branch)
        raise StorageError("git merge failed: " + (result.stderr.strip() or result.stdout.strip()))

    def head(self) -> str | None:
        """Return the last commit of the base, or ``None`` when there is none."""
        result = self._run(["rev-parse", "--verify", "--quiet", "HEAD"], check=False)
        return result.stdout.strip() if result.returncode == 0 else None

    def push(self, commit: str) -> None:
        """Push ``commit`` to the branch of the remote.

        A commit is pushed, and not the branch, so that commits made in the base
        while the push is running are simply left for the next one. The remote
        branch is replaced only where the new commits extend it; git refuses
        anything else.
        """
        result = self._run(
            ["push", "--quiet", REMOTE_NAME, f"{commit}:refs/heads/{self._branch}"],
            check=False,
        )
        if result.returncode == 0:
            return
        output = f"{result.stdout}\n{result.stderr}"
        rejected = (
            "[rejected]" in output
            or "non-fast-forward" in output
            or "fetch first" in output
            or "(stale info)" in output
        )
        if rejected:
            raise PushRejected(self._branch)
        raise StorageError("git push failed: " + (result.stderr.strip() or output.strip()))

    # -- Inside the repository ---------------------------------------------------

    def _remote_ref(self) -> str:
        """The remote branch as git names it locally, after a fetch."""
        return f"refs/remotes/{REMOTE_NAME}/{self._branch}"

    def _count(self, revision_range: str) -> int:
        """Return how many commits ``revision_range`` selects."""
        return int(self._run(["rev-list", "--count", revision_range]).stdout.strip())

    def _remote_exists(self) -> bool:
        """Tell whether the remote branch is known locally. Call after a fetch."""
        return (
            self._run(
                ["rev-parse", "--verify", "--quiet", self._remote_ref()], check=False
            ).returncode
            == 0
        )

    def _run(self, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
        return run_git(self._root, args, self._env, check)
