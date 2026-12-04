"""Publishing and reading which sessions are working right now.

The operations here are the only ones in the service that touch nothing in the
base. They do not take the base's lock, do not rescan, do not commit and do not
read a note: a beat arriving every few seconds must never queue behind a backup
push, and a board asking who is running must never wait on a scan.

Like a scope and a persona, presence is declared and never verified. It says
where a session believes it is working, which routes a reader's attention; it
grants nothing, and the identity of the publisher stays the token.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from ..domain.errors import BadRequestError
from ..domain.identity import Agent
from ..domain.layout import is_valid_id
from ..domain.timeutil import UTC
from ..rules.scope import matches_any
from ..rules.secrets import find_secrets
from ..storage.presence import Session
from .base import ServiceCore

#: What a session may say it is doing.
STATES = ("busy", "idle")


class PresenceOperations(ServiceCore):
    """Which sessions of which agents are alive, and what they are at."""

    def publish_presence(self, agent: Agent, sessions: Any) -> dict[str, Any]:
        """Record or renew the live sessions of the calling agent.

        The agent comes from the token, and what the body says about identity
        is ignored: an agent publishes its own sessions and no one else's. A
        record lives for the service's presence period and is then forgotten,
        so a session that goes away needs no closing call.

        The whole call is refused, with every problem listed, rather than
        taking the records that happen to be well formed: a board that shows
        half of what was published is worse than one that shows an error.
        """
        now = self._presence_now()
        given = sessions if isinstance(sessions, list) else None
        if given is None:
            raise BadRequestError("sessions must be a list, one item per session")
        problems: list[str] = []
        records = [self._session(agent, item, index, problems) for index, item in enumerate(given)]
        keys = [record.key for record in records if record is not None]
        if len(set(keys)) != len(keys):
            problems.append("two sessions share a key: each session needs a key of its own")
        self._check_room(agent, keys, now, problems)
        if problems:
            raise BadRequestError("; ".join(problems))
        self.presence.publish([record for record in records if record is not None], now)
        return self._listed(agent=agent.id, now=now)

    def list_presence(self, scope: str | None = None) -> dict[str, Any]:
        """Return the sessions that are alive, optionally those of one project.

        Any agent may read this: it is what a board is for. Unlike the listings
        of tasks and messages, it is **not** narrowed by the project of the
        caller's own session. A board has a project like any other session, and
        narrowing by it would show the board only itself.
        """
        return self._listed(scope=self._check_scope(scope), now=self._presence_now())

    # -- The parts ----------------------------------------------------------------

    def _presence_now(self) -> dt.datetime:
        """Return the current moment in UTC, without reading the base.

        The base's timezone is declared in its ``index``, and reading it here
        would put a file read in the path of every beat. Presence is compared
        between machines anyway, so an absolute moment is the right one.
        """
        return self.clock.now(UTC)

    def _listed(
        self, now: dt.datetime, agent: str | None = None, scope: str | None = None
    ) -> dict[str, Any]:
        """Return the live sessions, narrowed to one agent or one project."""

        def keep(session: Session) -> bool:
            if agent is not None and session.agent != agent:
                return False
            if scope is not None and not matches_any(scope, [session.scope or ""]):
                return False
            return True

        live = [session for session in self.presence.live(now) if keep(session)]
        return {
            "sessions": [session.to_dict(self.presence.seconds) for session in live],
            "count": len(live),
            "seconds": self.presence.seconds,
            "now": now.isoformat(timespec="seconds"),
            "scope": scope,
        }

    def _check_room(
        self, agent: Agent, keys: list[str], now: dt.datetime, problems: list[str]
    ) -> None:
        """Refuse a call that would take an agent over its allowance.

        Over the cap the call is refused rather than the oldest record evicted:
        presence is a small, self-renewing thing, and an agent that needs more
        room than this is using it as storage.
        """
        cap = self.limits.max_sessions
        if len(keys) > cap:
            problems.append(f"{len(keys)} sessions in one call, above the {cap} allowed")
            return
        live = {session.key for session in self.presence.live(now) if session.agent == agent.id}
        total = len(live | set(keys))
        if total > cap:
            problems.append(
                f"{total} live sessions for {agent.id!r}, above the {cap} allowed;"
                " let the ones that stopped expire, or publish fewer"
            )

    def _session(self, agent: Agent, item: Any, index: int, problems: list[str]) -> Session | None:
        """Turn one item of the body into a record, or add what is wrong with it."""
        where = f"session {index + 1}"
        if not isinstance(item, dict):
            problems.append(f"{where}: each session must be an object")
            return None
        key = self._short_text(item.get("key"), f"{where}: key", problems, required=True)
        state = str(item.get("state") or "").strip().lower()
        if state not in STATES:
            problems.append(f"{where}: state must be one of {', '.join(STATES)}")
        task = str(item.get("task") or "").strip() or None
        if task is not None and not is_valid_id(task):
            problems.append(f"{where}: task {task!r} is not the id of a task")
        label = self._short_text(item.get("label"), f"{where}: label", problems)
        if label and find_secrets(label):
            problems.append(
                f"{where}: the label looks like it holds a credential."
                " A label says what the session is doing, never a secret"
            )
        activity = self._short_text(item.get("last_activity"), f"{where}: last_activity", problems)
        engine = self._engine(item.get("engine"), f"{where}: engine", problems)
        scope = self._guarded(item.get("scope"), f"{where}: scope", problems)
        persona = self._guarded(item.get("persona"), f"{where}: persona", problems, persona=True)
        if key is None or state not in STATES:
            return None
        return Session(
            agent=agent.id,
            key=key,
            state=state,
            scope=scope,
            persona=persona,
            engine=engine,
            task=task,
            label=label,
            last_activity=activity,
        )

    def _engine(self, value: Any, where: str, problems: list[str]) -> str | None:
        """Return what kind of agent runs the session, or add what is wrong with it.

        One program may run sessions of several kinds on a single token, so the
        agent of the token does not say which. This does, and it is the only
        field a reader groups by, so it is folded to lower case rather than
        refused for its capitals: two spellings of one engine listed apart
        would be worse than a surprise in the echo.
        """
        if value is None or not str(value).strip():
            return None
        engine = str(value).strip().lower()
        if not is_valid_id(engine):
            problems.append(
                f"{where}: {engine!r} is not a name made of lowercase letters, digits and hyphens"
            )
            return None
        return engine

    def _short_text(
        self, value: Any, where: str, problems: list[str], required: bool = False
    ) -> str | None:
        """Return a short one-line text, or add what is wrong with it."""
        if value is None or not str(value).strip():
            if required:
                problems.append(f"{where} is required")
            return None
        text = str(value).strip()
        cap = self.limits.max_presence_characters
        if len(text) > cap:
            problems.append(f"{where} is longer than the {cap} characters allowed")
            return None
        if "\n" in text or "\r" in text:
            problems.append(f"{where} must be a single line")
            return None
        return text

    def _guarded(
        self, value: Any, where: str, problems: list[str], persona: bool = False
    ) -> str | None:
        """Check a scope or a persona, turning its refusal into a listed problem."""
        try:
            return self._check_persona(value) if persona else self._check_scope(value)
        except BadRequestError as refusal:
            problems.append(f"{where}: {refusal}")
            return None
