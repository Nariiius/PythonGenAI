"""Small deterministic slot parsers for English, Hinglish and Hindi digits."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

from ..domain.types import Frequency
from .guardrails import normalize_text

_NUMBER = re.compile(
    r"(?<![\w.,-])(?P<sign>-)?\s*(?:₹\s*)?(?P<inner_sign>-)?\s*"
    r"(?P<amount>[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)(?![\w]|[.,][0-9])"
)
_GROUPED = re.compile(r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3})")
_FOREIGN_CURRENCY = re.compile(
    r"\b(?:usd|eur|gbp|jpy|aud|cad|aed|dollars?|euros?|pounds?|yen|dirhams?)(?=\b|[0-9])"
)
_WEIGHT_UNIT = re.compile(r"\s*-?\s*(?:g|gms?|grams?|kgs?|kilograms?|oz|ounces?|tolas?)\b")
_ISO_DATE = re.compile(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b")
_ANCHOR_DAY = re.compile(r"\b(?:from|on|day)\s+(?:the\s+)?([0-9]{1,2})(?:st|nd|rd|th)?\b")


def amount_slot(text: str, *, schedule: bool = False) -> Decimal | None:
    normalized = normalize_text(text).translate(str.maketrans("−–—‒", "----"))
    if schedule:
        normalized = _ANCHOR_DAY.sub(" ", _ISO_DATE.sub(" ", normalized))
    if _FOREIGN_CURRENCY.search(normalized) or any(
        char != "₹" and unicodedata.category(char) == "Sc" for char in normalized
    ):
        return None
    normalized = re.sub(r"\b(?:minus|negative)\s+(?=₹?\s*[0-9])", "-", normalized)
    normalized = re.sub(r"-\s+(?=₹?\s*[0-9])", "-", normalized)
    matches = list(_NUMBER.finditer(normalized))
    if len(matches) != 1:
        return None
    match = matches[0]
    if _WEIGHT_UNIT.match(normalized, match.end()):
        return None
    raw = match["amount"]
    integer = raw.split(".", 1)[0]
    if "," in integer and not _GROUPED.fullmatch(integer):
        return None
    if len(integer.replace(",", "")) > 16:
        return None
    return Decimal(("-" if match["sign"] or match["inner_sign"] else "") + raw.replace(",", ""))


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
    match = _ANCHOR_DAY.search(_ISO_DATE.sub(" ", normalize_text(text)))
    return int(match.group(1)) if match else None
