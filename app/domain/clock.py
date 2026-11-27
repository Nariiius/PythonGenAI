"""Timezone-aware clock helpers.

Calendar decisions always use IST, independent of the host timezone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Clock:
    def now(self) -> datetime:  # pragma: no cover - interface
        raise NotImplementedError


class SystemClock(Clock):
    def now(self) -> datetime:
        return datetime.now(tz=UTC)


class FixedClock(Clock):
    """Mutable clock for tests and the internal due runner."""

    def __init__(self, value: datetime):
        if value.tzinfo is None:
            raise ValueError("FixedClock requires a timezone-aware datetime")
        self.value = value.astimezone(UTC)

    def now(self) -> datetime:
        return self.value

    def set(self, value: datetime) -> None:
        if value.tzinfo is None:
            raise ValueError("FixedClock requires a timezone-aware datetime")
        self.value = value.astimezone(UTC)

    def advance(self, **kwargs) -> None:
        from datetime import timedelta

        self.value = self.value + timedelta(**kwargs)


def today_ist(now: datetime) -> date:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(IST).date()


def utc_now_iso(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_utc(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must carry an offset")
    return parsed.astimezone(UTC)
