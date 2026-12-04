"""Which sessions are working right now, kept only in memory.

An agent often runs several sessions at once, one per project, and a board
that shows the work has no way to tell which of them is actually running: a
task says what there is to do, not whether anybody is at it this minute.

Presence answers only that, and it is deliberately the thinnest thing that
can: a record per session that an agent renews every so often and that
disappears on its own when the renewals stop. It is **not** part of the base.
It is not a note, it is never written to disk, it is not in the search index,
not in the graph, not checked by the lint, not committed to git and not pushed
by the backup. Losing all of it when the service restarts is the expected
behaviour, not a defect: the sessions republish within one period, and the
lasting record of the work is the task, which is in the base.

The records are kept by ``(agent, key)`` and merged, never replaced wholesale:
one token may well have more than one publisher, and a publisher that replaced
the whole set would erase the sessions of the other one until its next beat.
"""

from __future__ import annotations

import datetime as dt
import threading
from dataclasses import dataclass, replace
from typing import Any

#: How long a record lives without being renewed.
DEFAULT_SECONDS = 120


@dataclass(frozen=True)
class Session:
    """One session of one agent, as that agent last described it."""

    agent: str
    key: str
    state: str
    scope: str | None = None
    persona: str | None = None
    engine: str | None = None
    task: str | None = None
    label: str | None = None
    last_activity: str | None = None
    #: When the service received this record. The service's own clock, so that
    #: a reader never has to trust the clock of whoever published.
    seen_at: dt.datetime | None = None

    def to_dict(self, seconds: int) -> dict[str, Any]:
        """Return the record as a reader sees it, with when it expires."""
        seen = self.seen_at
        return {
            "agent": self.agent,
            "key": self.key,
            "state": self.state,
            "scope": self.scope,
            "persona": self.persona,
            "engine": self.engine,
            "task": self.task,
            "label": self.label,
            "last_activity": self.last_activity,
            "seen_at": seen.isoformat(timespec="seconds") if seen else None,
            "expires_at": (
                (seen + dt.timedelta(seconds=seconds)).isoformat(timespec="seconds")
                if seen
                else None
            ),
        }


class PresenceStore:
    """The live sessions, in memory, each expiring on its own."""

    def __init__(self, seconds: int = DEFAULT_SECONDS) -> None:
        #: How long a record lives without being renewed.
        self.seconds = seconds
        self._sessions: dict[tuple[str, str], Session] = {}
        self._lock = threading.Lock()

    def publish(self, sessions: list[Session], now: dt.datetime) -> None:
        """Record or renew each session, stamping it with the service's time.

        A key already present is updated. Nothing is removed here: a session
        that stops publishing goes away by expiring, which is what lets two
        publishers of one token live side by side.
        """
        with self._lock:
            for session in sessions:
                self._sessions[(session.agent, session.key)] = replace(session, seen_at=now)
            self._drop_expired(now)

    def live(self, now: dt.datetime) -> list[Session]:
        """Return the sessions that have not expired, oldest key first."""
        with self._lock:
            self._drop_expired(now)
            return sorted(self._sessions.values(), key=lambda s: (s.agent, s.key))

    def count_for(self, agent: str, now: dt.datetime) -> int:
        """Return how many live sessions ``agent`` has."""
        with self._lock:
            self._drop_expired(now)
            return sum(1 for key in self._sessions if key[0] == agent)

    def _drop_expired(self, now: dt.datetime) -> None:
        """Forget what has not been renewed. Call inside the lock."""
        deadline = now - dt.timedelta(seconds=self.seconds)
        for key, session in list(self._sessions.items()):
            if session.seen_at is None or session.seen_at < deadline:
                del self._sessions[key]
