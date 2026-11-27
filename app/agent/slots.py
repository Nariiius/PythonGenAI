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
_WEIGHT_UNIT = re.compile(
    r"\s*(?:(?:-|/|per)\s*)?(?:g|gms?|grams?|kgs?|kilograms?|oz|ounces?|tolas?)\b"
)
_ISO_DATE = re.compile(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b")
_ANCHOR_DAY = re.compile(r"\b(?:from|on|day)\s+(?:the\s+)?([0-9]{1,2})(?:st|nd|rd|th)?\b")


_SCALES = {
    "hundred": 100,
    "sau": 100,
    "thousand": 1000,
    "hazaar": 1000,
    "hazar": 1000,
    "hajar": 1000,
    "lakh": 100000,
    "lakhs": 100000,
    "lac": 100000,
}
_UNIT_WORDS = {
    "one": 1, "ek": 1, "two": 2, "do": 2, "three": 3, "teen": 3, "four": 4, "char": 4,
    "five": 5, "paanch": 5, "panch": 5, "six": 6, "chhe": 6, "seven": 7, "saat": 7,
    "eight": 8, "aath": 8, "nine": 9, "nau": 9, "ten": 10, "das": 10, "eleven": 11,
    "twelve": 12, "fifteen": 15, "twenty": 20, "bees": 20, "twentyfive": 25, "pachees": 25,
    "thirty": 30, "tees": 30, "forty": 40, "chalis": 40, "fifty": 50, "pachas": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
_SCALE_NAMES = "|".join(sorted(_SCALES, key=len, reverse=True))
_WORD_NAMES = "|".join(sorted(_UNIT_WORDS, key=len, reverse=True))
_SCALED_DIGITS = re.compile(
    rf"(?<![\w.,])(?P<n>[0-9]+(?:\.[0-9]+)?)(?:k\b|\s*(?P<s>{_SCALE_NAMES})\b)"
)
_SCALED_WORDS = re.compile(
    rf"\b(?P<n>(?:{_WORD_NAMES})(?:[\s-]+(?:{_WORD_NAMES}))?)\s+(?P<s>{_SCALE_NAMES})\b"
)


def _words_to_number(words: str) -> int | None:
    parts = re.split(r"[\s-]+", words)
    values = [_UNIT_WORDS[part] for part in parts]
    if len(values) == 1:
        return values[0]
    if values[0] % 10 == 0 and values[0] >= 20 and values[1] < 10:
        return values[0] + values[1]
    return None


def _expand_scaled_amounts(normalized: str) -> str:
    def digits(match: re.Match[str]) -> str:
        scale = _SCALES[match["s"]] if match["s"] else 1000
        return format(Decimal(match["n"]) * scale, "f")

    def words(match: re.Match[str]) -> str:
        number = _words_to_number(match["n"])
        return match[0] if number is None else str(number * _SCALES[match["s"]])

    return _SCALED_WORDS.sub(words, _SCALED_DIGITS.sub(digits, normalized))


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
    normalized = _expand_scaled_amounts(normalized)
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
    if len(dates) + len(relatives) <= 1 and not re.search(r"\b(?:kal|parso)\b", normalized):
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
