"""Exact INR and gold arithmetic.

The LLM never computes money.  Every rupee and gram value in the system
passes through this module, and all values are ``Decimal`` from string input.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from .types import AmountError, MoneyBreakdown

CENT = Decimal("0.01")
GRAM_UNIT = Decimal("0.0001")
GST_DIVISOR = Decimal("1.03")
MAX_INPUT_LENGTH = 24

_AMOUNT_SHAPE = re.compile(r"-?[0-9]{1,16}(?:\.[0-9]{1,2})?\Z")
_AMOUNT_ANY_PRECISION = re.compile(r"-?[0-9]{1,16}(?:\.[0-9]+)?\Z")
_RATE_SHAPE = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,2})?\Z")


def _decimal(raw: str) -> Decimal:
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError) as exc:  # pragma: no cover - guarded by regex
        raise AmountError("amount_invalid", "Enter a valid amount.", status=422) from exc


def parse_amount(raw: str, *, minimum: Decimal, maximum: Decimal) -> Decimal:
    """Parse a bounded, exact rupee amount from a string.

    Distinguishes bad shape, excess precision, below-minimum and above-cap so
    the chat and API can give a useful reason instead of a generic 422.
    """
    if not isinstance(raw, str):
        raise AmountError("amount_invalid", "Amount must be a string.", status=422)
    text = raw.strip()
    if not text or len(text) > MAX_INPUT_LENGTH:
        raise AmountError("amount_invalid", "Enter a valid amount.", status=422)
    if _AMOUNT_ANY_PRECISION.fullmatch(text) and not _AMOUNT_SHAPE.fullmatch(text):
        raise AmountError(
            "amount_precision",
            "Rupee amounts may have at most two decimal places.",
            status=422,
        )
    if not _AMOUNT_SHAPE.fullmatch(text):
        raise AmountError("amount_invalid", "Enter a valid amount.", status=422)

    value = _decimal(text)
    if not value.is_finite():
        raise AmountError("amount_invalid", "Enter a valid amount.", status=422)
    if value <= 0:
        raise AmountError(
            "amount_below_minimum",
            f"Purchase amount must be at least Rs {minimum:.2f}.",
            status=422,
            details={"minimum_inr": format(minimum, ".2f")},
        )
    if value < minimum:
        raise AmountError(
            "amount_below_minimum",
            f"The minimum digital-gold purchase is Rs {minimum:.2f}.",
            status=422,
            details={"minimum_inr": format(minimum, ".2f")},
        )
    if value > maximum:
        raise AmountError(
            "amount_above_maximum",
            f"The demo transaction cap is Rs {maximum:.2f}.",
            status=422,
            details={"maximum_inr": format(maximum, ".2f")},
        )
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_rate(raw: str) -> Decimal:
    """Parse a provider rate.  Any invalid response is a price failure."""
    if not isinstance(raw, str):
        raise AmountError("price_invalid", "The price source returned an invalid rate.", status=503)
    text = raw.strip()
    if not text or len(text) > 16 or not _RATE_SHAPE.fullmatch(text):
        raise AmountError("price_invalid", "The price source returned an invalid rate.", status=503)
    value = _decimal(text)
    if not value.is_finite() or value <= 0:
        raise AmountError("price_invalid", "The price source returned an invalid rate.", status=503)
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def format_inr(value: Decimal) -> str:
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def format_grams(value: Decimal) -> str:
    return format(value.quantize(GRAM_UNIT, rounding=ROUND_HALF_UP), ".4f")


def calculate_purchase(total: Decimal, rate: Decimal, *, maximum: Decimal) -> MoneyBreakdown:
    """Gross-up a total-payable amount by 3% GST and convert to grams.

    ``total_inr`` is what the user pays.  The gold value is the pre-GST
    portion; GST is the difference.  The invariant is checked before return.
    """
    if not isinstance(total, Decimal) or not isinstance(rate, Decimal):
        raise AmountError("amount_invalid", "Enter a valid amount.", status=422)
    if not total.is_finite() or not rate.is_finite():
        raise AmountError("amount_invalid", "Enter a valid amount.", status=422)
    if total <= 0 or total > maximum:
        raise AmountError(
            "amount_above_maximum" if total > maximum else "amount_below_minimum",
            "Amount is outside the permitted range.",
            status=422,
        )
    if rate <= 0:
        raise AmountError("price_invalid", "The price source returned an invalid rate.", status=503)

    with localcontext() as ctx:
        ctx.prec = 40
        gold = (total / GST_DIVISOR).quantize(CENT, rounding=ROUND_HALF_UP)
        gst = (total - gold).quantize(CENT, rounding=ROUND_HALF_UP)
        grams = (gold / rate).quantize(GRAM_UNIT, rounding=ROUND_HALF_UP)

    if gold + gst != total:
        raise AssertionError("GST gross-up invariant violated")
    if grams <= 0:
        raise AmountError(
            "amount_below_minimum",
            "This amount is too small to buy a recordable quantity of gold.",
            status=422,
        )
    return MoneyBreakdown(
        total_inr=total.quantize(CENT, rounding=ROUND_HALF_UP),
        gold_value_inr=gold,
        gst_inr=gst,
        buy_price_per_gram=rate.quantize(CENT, rounding=ROUND_HALF_UP),
        grams=grams,
    )
