from decimal import Decimal

import pytest

from app.domain.money import calculate_purchase, parse_amount, parse_rate
from app.domain.types import AmountError

RATE = Decimal("7768.00")
MAX = Decimal("200000.00")
MIN = Decimal("10.00")


@pytest.mark.parametrize(
    ("total", "gold", "gst", "grams"),
    [
        ("10.00", "9.71", "0.29", "0.0013"),
        ("100.00", "97.09", "2.91", "0.0125"),
        ("333.33", "323.62", "9.71", "0.0417"),
        ("500.00", "485.44", "14.56", "0.0625"),
        ("1000.00", "970.87", "29.13", "0.1250"),
        ("5000.00", "4854.37", "145.63", "0.6249"),
    ],
)
def test_published_gst_matrix(total, gold, gst, grams):
    result = calculate_purchase(Decimal(total), RATE, maximum=MAX)
    assert format(result.gold_value_inr, ".2f") == gold
    assert format(result.gst_inr, ".2f") == gst
    assert format(result.grams, ".4f") == grams
    assert result.gold_value_inr + result.gst_inr == result.total_inr


def test_half_up_rounding_is_observable():
    # 10 / 1.03 = 9.7087... -> 9.71.  Unrounded grams = 0.00025.
    result = calculate_purchase(Decimal("10.00"), Decimal("38840.00"), maximum=MAX)
    assert format(result.gold_value_inr, ".2f") == "9.71"
    assert format(result.gst_inr, ".2f") == "0.29"
    assert format(result.grams, ".4f") == "0.0003"


def test_invariant_holds_for_boundaries():
    for raw in ("10.00", "10.01", "333.33", "200000.00"):
        result = calculate_purchase(Decimal(raw), RATE, maximum=MAX)
        assert result.gold_value_inr + result.gst_inr == Decimal(raw)


def test_parse_accepts_both_bounds():
    assert parse_amount("10.00", minimum=MIN, maximum=MAX) == Decimal("10.00")
    assert parse_amount("200000.00", minimum=MIN, maximum=MAX) == Decimal("200000.00")


@pytest.mark.parametrize("raw", ["0", "0.00", "9.99", "-1", "-5000"])
def test_parse_rejects_below_minimum(raw):
    with pytest.raises(AmountError) as exc:
        parse_amount(raw, minimum=MIN, maximum=MAX)
    assert exc.value.code == "amount_below_minimum"


@pytest.mark.parametrize("raw", ["200000.01", "100000000000", "1e5", "NaN", "Infinity"])
def test_parse_rejects_above_cap_and_bad_shapes(raw):
    with pytest.raises(AmountError) as exc:
        parse_amount(raw, minimum=MIN, maximum=MAX)
    assert exc.value.code in {"amount_above_maximum", "amount_invalid"}


def test_parse_rejects_excess_precision_distinctly():
    with pytest.raises(AmountError) as exc:
        parse_amount("10.005", minimum=MIN, maximum=MAX)
    assert exc.value.code == "amount_precision"


@pytest.mark.parametrize("raw", ["Rs 10", "10,000", " 10.00 ", "10.", ".5", "+10", "10.0"])
def test_parse_shape_rules(raw):
    if raw.strip() in {"10.00", "10.0"}:
        assert parse_amount(raw, minimum=MIN, maximum=MAX) == Decimal("10.00")
    else:
        with pytest.raises(AmountError):
            parse_amount(raw, minimum=MIN, maximum=MAX)


def test_parse_rate_is_strict():
    assert parse_rate("7768.00") == RATE
    for bad in ("0", "-1", "1e3", "7768.001", "NaN", "Rs 7768"):
        with pytest.raises(AmountError):
            parse_rate(bad)
