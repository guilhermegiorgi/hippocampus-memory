"""Keeping a remote repository in step with the base, without anyone's attention.

The service commits every write it accepts. :class:`BackupSync` sends those
commits to a remote repository a short time after the last write, so that a
burst of writes is pushed together, and tries again on its own when the remote
cannot be reached. It also merges what the remote has that the base lacks, so
a base edited on another machine, or a note corrected on GitHub, comes back.

Edits made by hand in the files are committed too, right before a sync. The
files are the source of truth and anyone may correct them; a backup that
ignored them would not be a backup of the base.

Nothing here is on the path of a write: the sync runs in a thread of its own,
and a remote that is down slows nothing. Its state is reported by
:meth:`BackupSync.status`, for the owner and for a dashboard.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from .domain.errors import StorageError
from .storage.remote import Counts, MergeConflict, PushRejected, RemoteGit, redact

logger = logging.getLogger(__name__)

#: Wait after a write before pushing, in seconds.
DEFAULT_DELAY_SECONDS = 15.0

#: Wait before trying again after a failure, in seconds.
DEFAULT_RETRY_SECONDS = 300.0

#: The backup is not configured.
OFF = "off"
#: The base is on the remote and nothing new was written.
IDLE = "idle"
#: Commits are waiting to be pushed.
PENDING = "pending"
#: A sync is running.
SYNCING = "syncing"
#: Everything is on the remote.
SYNCED = "synced"
#: The last attempt failed: the remote could not be reached or refused.
ERROR = "error"
#: The remote and the base changed the same lines, and only a person can decide.
CONFLICT = "conflict"

#: Longest wait for the thread to finish an attempt in progress, in seconds.
_STOP_TIMEOUT_SECONDS = 250.0


class BackupSync:
    """Pushes the base to its remote when it changes, and reports how that goes."""

    def __init__(
        self,
        remote: RemoteGit,
        *,
        lock: threading.RLock,
        sweep: Callable[[], Any],
        rescan: Callable[[], Any],
        now: Callable[[], dt.datetime] | None = None,
        delay: float = DEFAULT_DELAY_SECONDS,
        retry: float = DEFAULT_RETRY_SECONDS,
    ) -> None:
        self._remote = remote
        #: The lock of the service. Files change only while it is held.
        self._lock = lock
        #: Commits the changes made outside the service. Called with the lock held.
        self._sweep = sweep
        #: Makes the service see the files a merge changed. Called with the lock held.
        self._rescan = rescan
        self._now = now or (lambda: dt.datetime.now(dt.UTC))
        self._delay = max(0.0, delay)
        self._retry = max(1.0, retry)

        self._attempt_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._state = IDLE
        self._unpushed = 0
        self._last_commit: str | None = None
        self._last_push_at: str | None = None
        self._last_error: str | None = None
        self._attempts = 0
        self._changed_during_sync = False
        #: Moment of the next attempt, on the monotonic clock. ``None`` when
        #: nothing is due.
        self._due: float | None = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- Life -----------------------------------------------------------------

    def start(self) -> None:
        """Start syncing on its own. The first sync is asked for at once."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="hippocampus-backup", daemon=True)
        self._thread.start()
        self.request()

    def stop(self) -> None:
        """Stop the thread, pushing first what is still waiting."""
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=_STOP_TIMEOUT_SECONDS)
            if thread.is_alive():
                logger.warning("The backup did not finish its attempt in time; stopping anyway.")
        with self._status_lock:
            waiting = self._state == PENDING
        if waiting:
            self._attempt()

    def request(self) -> None:
        """Ask for a sync soon. Called after every commit."""
        with self._status_lock:
            self._changed_during_sync = True
            if self._state != SYNCING:
                self._state = PENDING
            self._unpushed = max(self._unpushed, 1)
            self._due = time.monotonic() + self._delay
        self._wake.set()

    def run_once(self) -> dict[str, Any]:
        """Sync now, in the calling thread, and return the state of the backup."""
        self._attempt()
        return self.status()

    # -- State ----------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Return how the backup stands. The address of the remote never has a credential."""
        with self._status_lock:
            return {
                "state": self._state,
                "remote": redact(self._remote.url),
                "branch": self._remote.branch,
                "unpushed": self._unpushed,
                "last_commit": self._last_commit,
                "last_push_at": self._last_push_at,
                "last_error": self._last_error,
                "attempts": self._attempts,
            }

    # -- Inside ---------------------------------------------------------------

    def _loop(self) -> None:
        """Sleep until an attempt is due, then make it, until told to stop."""
        while not self._stop.is_set():
            with self._status_lock:
                due = self._due
            if due is None:
                # Nothing is due. Wake up now and then to notice a new request.
                self._wake.wait(1.0)
            else:
                remaining = due - time.monotonic()
                if remaining > 0:
                    self._wake.wait(remaining)
                    continue
                self._attempt()
            self._wake.clear()

    def _attempt(self) -> None:
        """Bring the remote in step with the base, once."""
        with self._attempt_lock:
            with self._status_lock:
                self._state = SYNCING
                self._attempts += 1
                self._last_error = None
                self._changed_during_sync = False
            error: str | None = None
            commit: str | None = None
            pushed = False
            try:
                # The files change only under the lock of the service, so that a
                # write and a merge never meet in the same file.
                with self._lock:
                    self._sweep()
                self._remote.fetch()
                with self._lock:
                    if self._remote.merge():
                        self._rescan()
                commit = self._remote.head()
                # A base with no commit yet has nothing to push.
                counts = self._remote.counts() if commit is not None else Counts(0, 0)
                if counts.ahead and commit is not None:
                    self._remote.push(commit)
                    pushed = True
            except MergeConflict as exc:
                self._finish(CONFLICT, str(exc), self._retry)
                return
            except PushRejected as exc:
                # The remote moved: merge soon, without waiting for the retry delay.
                self._finish(PENDING, str(exc), self._delay)
                return
            except StorageError as exc:
                error = str(exc)
                logger.warning("Backup failed: %s", error)
            with self._status_lock:
                if pushed:
                    self._last_commit = commit
                    self._last_push_at = self._now().isoformat(timespec="seconds")
                if not self._changed_during_sync:
                    self._unpushed = 0
            self._finish(ERROR if error else SYNCED, error, self._retry)

    def _finish(self, state: str, error: str | None, wait: float) -> None:
        """Record the outcome of an attempt and decide when the next one is due."""
        with self._status_lock:
            changed = self._changed_during_sync
            if state == SYNCED and not changed:
                # Everything is on the remote and nothing new was written.
                self._state, self._last_error, self._due = SYNCED, None, None
                return
            if changed and state in (SYNCED, PENDING):
                # Something was written during the attempt: push it soon.
                state, wait = PENDING, self._delay
            self._state = state
            self._last_error = error
            self._due = time.monotonic() + wait


def no_backup() -> dict[str, Any]:
    """Return the status of a service that has no remote configured."""
    return {
        "state": OFF,
        "remote": None,
        "branch": None,
        "unpushed": 0,
        "last_commit": None,
        "last_push_at": None,
        "last_error": None,
        "attempts": 0,
    }
