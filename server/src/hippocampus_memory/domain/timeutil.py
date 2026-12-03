"""Time handling for a base.

Dates follow ``YYYY-MM-DD`` and times are written in the timezone declared by
the base, so that every agent records the same clock regardless of where it
runs.
"""

from __future__ import annotations

import datetime as dt
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

UTC = dt.UTC
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def parse_date(value: str) -> dt.date:
    """Parse a ``YYYY-MM-DD`` date. Raises :class:`ValueError` if invalid."""
    return dt.date.fromisoformat(value.strip())


def is_date(value: str) -> bool:
    """Tell whether ``value`` is a valid ``YYYY-MM-DD`` date."""
    try:
        parse_date(value)
    except ValueError:
        return False
    return True


def parse_month(value: str) -> tuple[int, int]:
    """Parse a ``YYYY-MM`` month into ``(year, month)``. Raises ``ValueError``."""
    year_text, _, month_text = value.strip().partition("-")
    year, month = int(year_text), int(month_text)
    if not 1 <= month <= 12 or len(month_text) != 2 or len(year_text) != 4:
        raise ValueError(f"invalid month: {value!r}")
    return year, month


def load_timezone(name: str | None) -> dt.tzinfo:
    """Return the timezone called ``name``.

    An IANA name such as ``America/Cuiaba`` is expected. An empty or unknown
    name falls back to UTC, with a warning in the log, so that a typo in the
    index never stops the service.
    """
    if name:
        try:
            return ZoneInfo(str(name).strip())
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("Unknown timezone %r in the index; falling back to UTC.", name)
    return UTC


def timestamp(moment: dt.datetime) -> str:
    """Format a moment as ``YYYY-MM-DD HH:MM``."""
    return moment.strftime("%Y-%m-%d %H:%M")


def clock_time(moment: dt.datetime) -> str:
    """Format a moment as ``HH:MM``."""
    return moment.strftime("%H:%M")


def weekday(moment: dt.date) -> str:
    """Return the three-letter English weekday of ``moment``, as in ``Thu``."""
    return WEEKDAYS[moment.weekday()]


class Clock:
    """The service's source of time. Tests replace it to get fixed timestamps."""

    def now(self, tz: dt.tzinfo) -> dt.datetime:
        """Return the current moment, aware, in ``tz``."""
        return dt.datetime.now(tz)


class FixedClock(Clock):
    """A clock that always reports the same moment."""

    def __init__(self, moment: dt.datetime) -> None:
        self.moment = moment

    def now(self, tz: dt.tzinfo) -> dt.datetime:
        return self.moment.astimezone(tz)
