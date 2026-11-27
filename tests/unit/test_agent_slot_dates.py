from datetime import date

import pytest

from app.agent.slots import amount_slot, anchor_day_slot, sip_date_slots
from app.domain.types import DomainError

TODAY = date(2026, 11, 27)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SIP of 500 monthly starting 29 Feb 2028", date(2028, 2, 29)),
        ("SIP of 500 monthly starting 5th March 2027", date(2027, 3, 5)),
        ("SIP of 500 monthly starting March 5, 2027", date(2027, 3, 5)),
        ("SIP of 500 daily starting 27 november", date(2026, 11, 27)),
        ("SIP of 500 daily starting 26 november", date(2027, 11, 26)),
        ("SIP of 500 daily from 1 sept 2027", date(2027, 9, 1)),
    ],
)
def test_natural_start_dates_are_resolved_and_do_not_leak_into_amount_or_anchor(text, expected):
    assert sip_date_slots(text, TODAY) == (expected, None)
    assert amount_slot(text, schedule=True) == 500
    assert anchor_day_slot(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "SIP of 500 monthly starting 31 Feb 2027",
        "SIP of 500 monthly starting in May",
        "SIP of 500 monthly start 1 Jan and 2 Feb 2027",
        "SIP of 500 monthly starting next Monday",
    ],
)
def test_invalid_or_ambiguous_start_dates_ask_for_a_clear_date(text):
    with pytest.raises(DomainError) as error:
        sip_date_slots(text, TODAY)
    assert error.value.code == "sip_start_unclear"


def test_anchor_day_still_works_beside_natural_dates():
    text = "SIP of 500 monthly on the 31st starting 5 March 2027"
    assert sip_date_slots(text, TODAY) == (date(2027, 3, 5), 31)


@pytest.mark.parametrize(
    "text",
    [
        "Start a monthly SIP of 500 on gold",
        "Save 500 monthly from my account",
        "Start next SIP of 500 weekly",
    ],
)
def test_non_date_prepositions_do_not_make_sip_start_unclear(text):
    assert sip_date_slots(text, TODAY) == (None, None)
