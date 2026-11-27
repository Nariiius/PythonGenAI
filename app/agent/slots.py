"""Small deterministic slot parsers for English, Hinglish and Hindi digits."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from ..domain.types import Frequency
from .guardrails import normalize_text

_NUMBER = re.compile(r"(?<![\w.])(-?[0-9]{1,16}(?:\.[0-9]+)?)(?![\w.])")


def amount_slot(text: str) -> Decimal | None:
    match = _NUMBER.search(normalize_text(text).replace(",", ""))
    if not match:
        return None
    try:
        amount = Decimal(match.group(1))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def frequency_slot(text: str) -> Frequency | None:
    normalized = normalize_text(text)
    if any(word in normalized for word in ("daily", "every day", "roz")):
        return Frequency.DAILY
    if any(word in normalized for word in ("weekly", "every week", "hafta")):
        return Frequency.WEEKLY
    if any(word in normalized for word in ("monthly", "every month", "mahina", "month")):
        return Frequency.MONTHLY
    return None


def anchor_day_slot(text: str) -> int | None:
    match = re.search(
        r"\b(?:from|on|day)\s+(?:the\s+)?([0-9]{1,2})(?:st|nd|rd|th)?\b",
        normalize_text(text),
    )
    return int(match.group(1)) if match else None
