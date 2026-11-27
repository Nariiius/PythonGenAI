from datetime import date

import pytest

from app.domain.sip_schedule import (
    clamp_month,
    first_on_or_after,
    next_occurrence,
    plan_schedule,
    resume_date,
)
from app.domain.types import DomainError, Frequency, SipRequest


def test_month_end_clamping_recovers_anchor():
    jan = date(2027, 1, 31)
    feb = next_occurrence(jan, Frequency.MONTHLY, 31)
    mar = next_occurrence(feb, Frequency.MONTHLY, 31)
    apr = next_occurrence(mar, Frequency.MONTHLY, 31)
    assert feb == date(2027, 2, 28)
    assert mar == date(2027, 3, 31)
    assert apr == date(2027, 4, 30)


def test_leap_february():
    assert clamp_month(2028, 2, 31) == date(2028, 2, 29)
    assert clamp_month(2028, 2, 30) == date(2028, 2, 29)
    assert clamp_month(2027, 2, 31) == date(2027, 2, 28)


def test_december_to_january():
    assert next_occurrence(date(2027, 12, 31), Frequency.MONTHLY, 31) == date(2028, 1, 31)


def test_daily_and_weekly_steps():
    assert next_occurrence(date(2027, 1, 1), Frequency.DAILY, None) == date(2027, 1, 2)
    assert next_occurrence(date(2027, 1, 1), Frequency.WEEKLY, None) == date(2027, 1, 8)


def test_first_on_or_after_keeps_weekday_and_anchor():
    assert first_on_or_after(date(2027, 1, 4), date(2027, 1, 10), Frequency.WEEKLY, None) == date(
        2027, 1, 11
    )
    assert first_on_or_after(date(2027, 1, 1), date(2027, 1, 5), Frequency.DAILY, None) == date(
        2027, 1, 5
    )
    assert first_on_or_after(date(2027, 1, 31), date(2027, 2, 1), Frequency.MONTHLY, 31) == date(
        2027, 2, 28
    )
    assert first_on_or_after(date(2027, 1, 31), date(2027, 3, 1), Frequency.MONTHLY, 31) == date(
        2027, 3, 31
    )


def test_plan_monthly_anchor_31():
    terms = plan_schedule(
        SipRequest(
            total_inr=__import__("decimal").Decimal("500.00"),
            frequency=Frequency.MONTHLY,
            anchor_day=31,
        ),
        date(2027, 1, 30),
    )
    assert terms.start_date == date(2027, 1, 31)
    assert terms.anchor_day == 31
    assert terms.next_dates == (date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31))
    assert terms.adjusted is False


def test_plan_past_monthly_is_adjusted():
    from decimal import Decimal

    terms = plan_schedule(
        SipRequest(
            total_inr=Decimal("500.00"), frequency=Frequency.MONTHLY, start_date=date(2027, 1, 31)
        ),
        date(2027, 3, 5),
    )
    assert terms.requested_start_date == date(2027, 1, 31)
    assert terms.start_date == date(2027, 3, 31)
    assert terms.adjusted is True
    assert terms.anchor_day == 31


def test_plan_past_weekly_starts_tomorrow_weekday():
    from decimal import Decimal

    terms = plan_schedule(
        SipRequest(
            total_inr=Decimal("1000.00"),
            frequency=Frequency.WEEKLY,
            start_date=date(2027, 3, 1),
        ),
        date(2027, 3, 5),
    )
    assert terms.adjusted is True
    assert terms.start_date == date(2027, 3, 8)


def test_plan_daily_defaults_today():
    from decimal import Decimal

    terms = plan_schedule(
        SipRequest(total_inr=Decimal("100.00"), frequency=Frequency.DAILY), date(2027, 3, 5)
    )
    assert terms.start_date == date(2027, 3, 5)
    assert terms.next_dates == (date(2027, 3, 5), date(2027, 3, 6), date(2027, 3, 7))


def test_plan_rejects_anchor_on_daily_and_bad_anchor_date():
    from decimal import Decimal

    with pytest.raises(DomainError):
        plan_schedule(
            SipRequest(total_inr=Decimal("100.00"), frequency=Frequency.DAILY, anchor_day=3),
            date(2027, 3, 5),
        )
    with pytest.raises(DomainError):
        plan_schedule(
            SipRequest(
                total_inr=Decimal("100.00"),
                frequency=Frequency.MONTHLY,
                start_date=date(2027, 2, 27),
                anchor_day=31,
            ),
            date(2027, 1, 1),
        )


def test_resume_skips_paused_slots():
    assert resume_date(date(2027, 1, 31), date(2027, 3, 5), Frequency.MONTHLY, 31) == date(
        2027, 3, 31
    )
    assert resume_date(date(2027, 1, 31), date(2027, 3, 31), Frequency.MONTHLY, 31) == date(
        2027, 4, 30
    )
    assert resume_date(date(2027, 3, 1), date(2027, 2, 27), Frequency.DAILY, None) == date(
        2027, 3, 1
    )
