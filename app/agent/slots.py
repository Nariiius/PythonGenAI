"""Small deterministic slot parsers for English, Hinglish and Hindi digits."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal

from ..domain.types import DomainError, Frequency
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


_RELATIVE_SIP_START = re.compile(r"\b(?:today|tomorrow|yesterday|aaj)\b")
_DATE_CUE = re.compile(
    r"\b(?:start(?:ing)? (?:on|from)|begin(?:ning)?|effective|from|on|next|kal|parso|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"january|february|march|april|june|july|august|september|october|november|december)\b"
)


def sip_date_slots(text: str, today: date) -> tuple[date | None, int | None]:
    normalized = normalize_text(text)
    dates = _ISO_DATE.findall(normalized)
    relatives = _RELATIVE_SIP_START.findall(normalized)
    anchor = anchor_day_slot(text)
    if (
        len(dates) + len(relatives) <= 1
        and not re.search(r"\b(?:kal|parso)\b", normalized)
    ):
        if dates:
            try:
                return date.fromisoformat(dates[0]), anchor
            except ValueError:
                pass
        elif relatives:
            offset = {"today": 0, "aaj": 0, "tomorrow": 1, "yesterday": -1}[relatives[0]]
            return today + timedelta(days=offset), anchor
        elif not _DATE_CUE.search(_ANCHOR_DAY.sub(" ", normalized)):
            return None, anchor
    raise DomainError(
        "sip_start_unclear",
        "Please specify the start date as YYYY-MM-DD, today, tomorrow or yesterday.",
        status=422,
    )
