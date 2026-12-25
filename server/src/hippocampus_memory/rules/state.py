"""The State of a workstream: how it is read, written and found to be behind.

A workstream says where it stands in a dated block, ``**State (2026-01-31):**``.
That block is what an agent reads to pick the work up, so it has to follow the
work. Entries and tasks keep growing on their own, one write at a time; the
State only moves when somebody rewrites it, and a base full of fresh entries
under an old State reads as a base nobody updates.

This module holds the three rules that keep it moving, and touches no file:

- **Reading.** Which block of a note is the current one, whatever hand wrote it.
- **Writing.** Where a new block goes. What was there before stays in the note:
  below it, or as a dated entry when the same agent wrote it on the same day.
- **Freshness.** How much happened after the State was written. The service
  sees entries and tasks, not commits, so that is what it counts.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..domain.notes import Note

#: How many changes after the State, on the same day, leave it behind. A change
#: on a later day leaves it behind on its own.
BEHIND_CHANGES = 5

#: Most blocks a workstream keeps before the oldest ones should be summarized.
MAX_STATE_BLOCKS = 5

#: Longest State, and longest ``Next`` or ``Open``. A State is what one reads
#: before starting; the history is in the entries and in the tasks.
MAX_STATE_CHARACTERS = 1500
MAX_LINE_CHARACTERS = 600

#: Opens a State: as a label, as a heading, or at the start of a dated entry.
_LABEL = re.compile(
    r"^[ \t]*(?P<entry>- \d{4}-\d{2}-\d{2} \d{2}:\d{2}[ \t]+)?(?:\*\*|#{2,6}[ \t]+)?"
    r"State \((?P<date>\d{4}-\d{2}-\d{2})(?:[ ,T]+(?P<time>\d{2}:\d{2}))?[^)\n]{0,40}\)"
    r"(?::\*\*|\*\*:?|:)?[ \t]*(?:[—–][ \t]*)?",
    re.MULTILINE,
)

#: A dated entry, as the service writes it.
_ENTRY = re.compile(r"^- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) ", re.MULTILINE)

#: What ends a State: a heading, another bold label or a dated entry.
_END = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]|\*\*[^*\n]+\*\*)|^- \d{4}-\d{2}-\d{2} \d{2}:\d{2} ", re.MULTILINE
)

#: The lines of a block that say what comes next and what is missing.
_FIELD = re.compile(r"^- (Next|Open): (.+)$", re.MULTILINE)

_HEADING = re.compile(r"^#[ \t]+.+$", re.MULTILINE)
_BLANK = re.compile(r"\n[ \t]*\n")


@dataclass(frozen=True)
class StateBlock:
    """One State found in a note."""

    date: str
    time: str | None
    text: str
    next: str | None
    open: str | None
    #: Where the block is in the body.
    start: int
    end: int
    #: True when the block is a label of the note, and not part of an entry.
    top_level: bool

    @property
    def moment(self) -> str:
        """The moment of the block, comparable with the stamp of an entry.

        A block that gives no time stands for the whole of its day, so that the
        entries of that day do not count as later than it.
        """
        return f"{self.date} {self.time or '24:00'}"

    def to_dict(self) -> dict[str, Any]:
        """Return the block as the adapters show it."""
        return {
            "date": self.date,
            "time": self.time,
            "text": self.text,
            "next": self.next,
            "open": self.open,
        }


def state_blocks(body: str) -> list[StateBlock]:
    """Return every State of a note, in the order of the text."""
    first_entry = _ENTRY.search(body)
    entries_from = first_entry.start() if first_entry else len(body)
    blocks: list[StateBlock] = []
    for match in _LABEL.finditer(body):
        try:
            date = dt.date.fromisoformat(match["date"]).isoformat()
        except ValueError:
            continue
        found = _END.search(body, match.end())
        end = found.start() if found else len(body)
        if match["time"]:
            # A block written by the service is one run of lines: what follows
            # the blank line, such as the thread of the note, is not part of it.
            blank = _BLANK.search(body, match.end(), end)
            if blank and body[match.end() : blank.start()].strip():
                end = blank.start()
        content = body[match.end() : end]
        fields = {name: value.strip() for name, value in _FIELD.findall(content)}
        text = _FIELD.sub("", content).strip()
        if not text:
            continue
        blocks.append(
            StateBlock(
                date=date,
                time=match["time"],
                text=text,
                next=fields.get("Next"),
                open=fields.get("Open"),
                start=match.start(),
                end=end,
                top_level=match["entry"] is None and match.start() < entries_from,
            )
        )
    return blocks


def latest_state(body: str) -> StateBlock | None:
    """Return the current State of a note, or ``None`` when it has none.

    The latest date wins. On the same day, a block that says its time wins over
    one that does not. Between equals, the one further down the text wins, as
    text grows downwards — except between two blocks written by the service,
    which puts the newest above.
    """
    latest: StateBlock | None = None
    for block in state_blocks(body):
        if latest is None:
            latest = block
            continue
        new, old = (block.date, block.time or ""), (latest.date, latest.time or "")
        placed = block.time is not None and block.top_level and latest.top_level
        if new > old or (new == old and not placed):
            latest = block
    return latest


def state_problem(state: str, next_step: str, open_items: str) -> str | None:
    """Return why a State cannot be written, or ``None`` when it can."""
    if not state:
        return "a State says where the workstream stands; the text is empty"
    if len(state) > MAX_STATE_CHARACTERS:
        return (
            f"the State has {len(state)} characters and the limit is {MAX_STATE_CHARACTERS}:"
            " keep what the next session needs, and leave the history in entries and tasks"
        )
    for name, value in (("next", next_step), ("open", open_items)):
        if len(value) > MAX_LINE_CHARACTERS:
            return (
                f"`{name}` has {len(value)} characters and the limit is {MAX_LINE_CHARACTERS}:"
                " link the task or the note that holds the detail"
            )
    if _END.search(state) or _LABEL.search(state):
        return (
            "the State is one block: no line of it starts with a heading, a bold label or a"
            " dated entry. Use plain text or bullets"
        )
    return None


def render_state(
    stamp: str, state: str, next_step: str, open_items: str, attribution: str
) -> str:
    """Return a State block, as one run of lines without a blank one."""
    text = "\n".join(line.rstrip() for line in state.splitlines() if line.strip())
    lines = [f"**State ({stamp}):** {text} ({attribution})"]
    for name, value in (("Next", next_step), ("Open", open_items)):
        if value:
            lines.append(f"- {name}: {' '.join(value.split())}")
    return "\n".join(lines)


def place_state(body: str, block: str, agent_id: str, today: str) -> tuple[str, str | None]:
    """Return the note with ``block`` as its current State, and the one it took the place of.

    The new block goes above the ones that were there, which stay as history.
    The one exception is a block of the same agent and of the same day, when it
    still is the current one: the new block takes its place, and the old one
    becomes a dated entry at the end of the note. A State kept up to date during
    a day of work then does not pile up, and nothing leaves the note: several
    sessions may write under one agent, and one never erases what another said.
    """
    current = latest_state(body)
    signed = re.compile(rf"\({re.escape(agent_id)}(?:; [^\n]*)?\)[ \t]*$")
    if (
        current is not None
        and current.top_level
        and current.time is not None
        and current.date == today
        and signed.search(current.text)
    ):
        rest = body[current.end :]
        if rest.strip() and not rest.startswith("\n"):
            rest = "\n\n" + rest
        placed = (body[: current.start] + block + rest).rstrip("\n")
        earlier = _as_entry(current)
        separator = "\n" if _ENTRY.search(placed) else "\n\n"
        return placed + separator + earlier + "\n", earlier
    at = _place_of_state(body)
    before, after = body[:at].rstrip("\n"), body[at:].lstrip("\n")
    return "\n\n".join(part for part in (before, block, after) if part.strip()), None


def _as_entry(block: StateBlock) -> str:
    """Return a State that is no longer the current one as a dated entry of one line."""
    parts = [f"State: {block.text}"]
    if block.next:
        parts.append(f"Next: {block.next}")
    if block.open:
        parts.append(f"Open: {block.open}")
    return f"- {block.date} {block.time} " + " ".join(" — ".join(parts).split())


def _place_of_state(body: str) -> int:
    """Return where the current State belongs: above the others, below the definition."""
    for block in state_blocks(body):
        if block.top_level:
            return block.start
    heading = _HEADING.search(body)
    start = heading.end() if heading else 0
    lead = re.compile(r"\s*").match(body, start)
    first = lead.end() if lead else start
    if first >= len(body) or body.startswith(("- ", "#", "**"), first):
        # The note goes straight to its content, without a definition.
        return first
    blank = _BLANK.search(body, first)
    return blank.end() if blank else len(body)


@dataclass(frozen=True)
class Freshness:
    """How far the work of a workstream went after its State."""

    state: StateBlock | None
    #: Entries and tasks after the State.
    changes: int
    #: Moment of the last one, as the entry gives it.
    last_change: str | None

    @property
    def behind(self) -> bool:
        """Tell whether the State no longer says where the work stands."""
        if not self.changes or self.last_change is None:
            return False
        if self.state is None or self.changes >= BEHIND_CHANGES:
            return True
        return self.last_change[:10] > self.state.date

    @property
    def days_behind(self) -> int:
        """Days between the State and the last change, or 0 when either is missing."""
        if self.state is None or self.last_change is None:
            return 0
        last = dt.date.fromisoformat(self.last_change[:10])
        return max(0, (last - dt.date.fromisoformat(self.state.date)).days)


def freshness(workstream: Note, tasks: Iterable[Note], curator: str | None = None) -> Freshness:
    """Measure the State of ``workstream`` against its own entries and its ``tasks``.

    What the curator writes in the workstream is housekeeping — a title, a link
    to a parent — and does not move the work, so it is not counted there.
    """
    state = latest_state(workstream.body)
    since = state.moment if state else ""
    moments = [
        stamp
        for stamp, text in _entries(workstream.body)
        if not (curator and re.search(rf"\({re.escape(curator)}[;)]", text))
    ]
    for task in tasks:
        moments += [stamp for stamp, _ in _entries(task.body)]
        opened = str(task.frontmatter.get("opened_at") or "").strip()
        if opened:
            moments.append(opened)
    later = [moment for moment in moments if moment > since]
    return Freshness(state=state, changes=len(later), last_change=max(later, default=None))


def _entries(body: str) -> list[tuple[str, str]]:
    """Return the dated entries of a note: the stamp and the text of each."""
    matches = list(_ENTRY.finditer(body))
    entries = []
    for number, match in enumerate(matches, start=1):
        end = matches[number].start() if number < len(matches) else len(body)
        entries.append((match.group(1), body[match.end() : end]))
    return entries
