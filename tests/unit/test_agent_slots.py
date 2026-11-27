from decimal import Decimal

import pytest

from app.agent.slots import amount_slot


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ek hazaar ka gold khareedna hai", Decimal("1000")),
        ("buy gold worth ten thousand rupees", Decimal("10000")),
        ("twenty five thousand", Decimal("25000")),
        ("twenty-five thousand", Decimal("25000")),
        ("thirty seven thousand", Decimal("37000")),
        ("paanch sau ka gold", Decimal("500")),
        ("de do hazaar ka gold", Decimal("2000")),
        ("2 lakh", Decimal("200000")),
        ("1.5 lakh", Decimal("150000")),
        ("buy gold for 10k", Decimal("10000")),
        ("buy 24k gold for 500 rupees", Decimal("500")),
        ("buy gold worth rs 24k", Decimal("24000")),
        ("5 hundred rupees", Decimal("500")),
    ],
)
def test_amount_words_and_scale_suffixes_become_exact_decimals(text, expected):
    assert amount_slot(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "two lakh fifty thousand",
        "5kg gold",
        "5 hundred grams",
        "ten thousand dollars",
        "do ka gold",
        "ek hazaar aur do hazaar",
        "buy 24k gold",
        "22kt sona",
        "18 carat gold",
    ],
)
def test_ambiguous_or_non_rupee_amounts_are_not_guessed(text):
    assert amount_slot(text) is None


def test_scaled_amounts_cannot_combine_with_another_number():
    assert amount_slot("sip of 5k 20 monthly", schedule=True) is None
