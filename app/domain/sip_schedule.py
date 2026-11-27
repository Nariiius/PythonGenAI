"""Monthly clamping and SIP date planning.

Monthly schedules remember their original day-of-month anchor.  A 31st SIP
therefore recovers to the 31st after February, rather than drifting to 28.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from .types import DomainError, Frequency, ScheduleTerms, SipRequest

MIN_YEAR = 2000
MAX_YEAR = 2099


def clamp_month(year: int, month: int, anchor_day: int) -> date:
    if not 1 <= anchor_day <= 31:
        raise DomainError("invalid_anchor", "Day of month must be between 1 and 31.", status=422)
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(anchor_day, last))


def _check_year(value: date) -> None:
    if not MIN_YEAR <= value.year <= MAX_YEAR:
        raise DomainError(
            "date_out_of_range",
            f"Dates must fall between {MIN_YEAR} and {MAX_YEAR}.",
            status=422,
        )


def next_occurrence(previous: date, frequency: Frequency, anchor_day: int | None) -> date:
    _check_year(previous)
    if frequency == Frequency.DAILY:
        result = previous + timedelta(days=1)
    elif frequency == Frequency.WEEKLY:
        result = previous + timedelta(days=7)
    else:
        if anchor_day is None:
            raise DomainError("invalid_anchor", "Monthly schedules need an anchor day.", status=422)
        year, month = previous.year, previous.month + 1
        if month == 13:
            year, month = year + 1, 1
        result = clamp_month(year, month, anchor_day)
    _check_year(result)
    return result


def first_on_or_after(
    base: date,
    target: date,
    frequency: Frequency,
    anchor_day: int | None,
) -> date:
    _check_year(base)
    _check_year(target)
    if target <= base:
        return base
    if frequency in (Frequency.DAILY, Frequency.WEEKLY):
        step = 1 if frequency == Frequency.DAILY else 7
        delta = (target - base).days
        jumps = (delta + step - 1) // step
        result = base + timedelta(days=jumps * step)
        _check_year(result)
        return result
    if anchor_day is None:
        raise DomainError("invalid_anchor", "Monthly schedules need an anchor day.", status=422)
    candidate = clamp_month(target.year, target.month, anchor_day)
    if candidate < target:
        year, month = target.year, target.month + 1
        if month == 13:
            year, month = year + 1, 1
        candidate = clamp_month(year, month, anchor_day)
    _check_year(candidate)
    return candidate


def plan_schedule(request: SipRequest, today: date) -> ScheduleTerms:
    """Validate a SIP request and return approved terms plus three dates."""
    _check_year(today)
    frequency = request.frequency
    anchor = request.anchor_day
    requested = request.start_date

    if frequency != Frequency.MONTHLY and anchor is not None:
        raise DomainError("invalid_anchor", "Only monthly SIPs accept an anchor day.", status=422)
    if frequency == Frequency.MONTHLY:
        if anchor is None:
            anchor = requested.day if requested is not None else today.day
        if not 1 <= anchor <= 31:
            raise DomainError(
                "invalid_anchor", "Day of month must be between 1 and 31.", status=422
            )
        if requested is not None:
            expected = clamp_month(requested.year, requested.month, anchor)
            if requested != expected:
                raise DomainError(
                    "invalid_anchor_date",
                    "The start date must equal that month's clamped anchor date.",
                    status=422,
                )
        start = requested or clamp_month(today.year, today.month, anchor)
        if start < today:
            start = first_on_or_after(start, today + timedelta(days=1), frequency, anchor)
    else:
        start = today if requested is None else requested
        if start < today:
            start = first_on_or_after(start, today + timedelta(days=1), frequency, None)

    if requested is not None:
        _check_year(requested)
    _check_year(start)

    adjusted = requested is not None and start != requested
    dates: list[date] = [start]
    cursor = start
    for _ in range(2):
        cursor = next_occurrence(cursor, frequency, anchor)
        dates.append(cursor)
    return ScheduleTerms(
        total_inr=request.total_inr,
        frequency=frequency,
        requested_start_date=requested,
        start_date=start,
        anchor_day=anchor if frequency == Frequency.MONTHLY else None,
        adjusted=adjusted,
        next_dates=(dates[0], dates[1], dates[2]),
    )


def resume_date(start: date, today: date, frequency: Frequency, anchor_day: int | None) -> date:
    """First anchored occurrence strictly after ``today``, never before start."""
    return first_on_or_after(start, today + timedelta(days=1), frequency, anchor_day)
