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
    r"\b(?:usd|eur|gbp|jpy|aud|cad|aed|sgd|dollars?|euros?|pounds?|yen|dirhams?)(?=\b|[0-9])"
)
_WEIGHT_UNIT = re.compile(
    r"\s*(?:(?:-|/|per)\s*)?(?:g|gms?|grams?|mgs?|milligrams?|kgs?|kilograms?|oz|ounces?|tolas?)\b"
)
_NEGATIVE_PREFIX = re.compile(
    r"(?:\b(?:minus|negative)\s+|-\s*)(?:(?:rs\.?|inr|rupees?)\s*)?(?=₹?\s*[0-9])"
)
_AMOUNT_CONTINUATION = re.compile(
    r"\s*-\s*₹?\s*[0-9]|\s+(?:(?:(?:rupees?|rupay[ea]?|inr|rs\.?) )?and )?"
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b(?![- ]time\b)"
)
_ISO_DATE = re.compile(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b")
_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4,
    "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11,
    "nov": 11, "december": 12, "dec": 12,
}  # fmt: skip
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_NATURAL_DATE = re.compile(
    rf"\b(?:(?P<d1>[0-9]{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m1>{_MONTH})"
    rf"(?:,?\s+(?P<y1>[0-9]{{4}}))?"
    rf"|(?P<m2>{_MONTH})\s+(?P<d2>[0-9]{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y2>[0-9]{{4}}))?)\b"
)
_ANCHOR_DAY = re.compile(r"\b(?:from|on|day)\s+(?:the\s+)?([0-9]{1,2})(?:st|nd|rd|th)?\b")
_TIME_UNIT = r"(?:hours?|days?|weekdays?|weekends?|weeks?|fortnights?|months?|quarters?|years?)"
_VARIABLE_INTERVAL = re.compile(
    rf"\b(?:(?:every|each|per) (?!single )(?:[a-z]+(?:-[a-z]+)?|[0-9]+(?:st|nd|rd|th)?)"
    rf"|(?:twice|thrice|[0-9]+ times) (?:a|per|each|every)) {_TIME_UNIT}\b"
)
_WEEKDAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_WEEKDAY_CADENCE = re.compile(
    rf"\b(?:(?:every|each)(?: (?:single|other|alternate|second|third|[0-9]+(?:st|nd|rd|th)?))?"
    rf" {_WEEKDAY}s?|(?:on )?{_WEEKDAY}s)\b"
)
_PERIOD_PREFIX = r"(?:(?:every|each)(?: single)?|per|a)"
_RELATIVE_TIME = r"(?! (?:ago|later|from now)\b)"
_CADENCE = re.compile(
    rf"(?P<unsupported>{_VARIABLE_INTERVAL.pattern}|{_WEEKDAY_CADENCE.pattern}|"
    r"\b(?:weekdays?|weekends?|fortnight(?:s|ly)?|"
    r"(?:bi|semi)[ -]?(?:weekly|monthly|annually)|quarterly|yearly|annually|hourly|"
    r"(?:every|each|per|a) (?:hour|quarter|year))\b)"
    rf"|(?P<daily>\b(?:daily|{_PERIOD_PREFIX} day{_RELATIVE_TIME}|roz(?:ana)?|har din)\b)"
    rf"|(?P<weekly>\b(?:weekly|{_PERIOD_PREFIX} week{_RELATIVE_TIME}|hafta|hafte)\b)"
    rf"|(?P<monthly>\b(?:monthly|{_PERIOD_PREFIX} month{_RELATIVE_TIME}|mahina|mahine|maheene)\b)"
)
_RECURRING_HINT = re.compile(r"\b(?:recurring|regularly|on a schedule)\b")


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
    "crore": 10000000,
    "crores": 10000000,
    "million": 1000000,
    "millions": 1000000,
    "billion": 1000000000,
    "billions": 1000000000,
    "trillion": 1000000000000,
    "trillions": 1000000000000,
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
    rf"(?<![\w.,])(?P<n>[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)(?:k\b|\s*(?P<s>{_SCALE_NAMES})\b)"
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


_KARAT = re.compile(
    r"(?<!₹)(?<!\brs )(?<!\binr )(?<!\brs\.)"
    r"\b(?:(?:14|18|22|24)\s*(?:k|kt|karat|carat)|[0-9]{1,3}[\s-]*(?:kt|karat|carat))\b"
    r"(?!\s*(?:rupees?|rupay[ea]?|rs\.?|inr)\b)"
)


def _normalize_amount(normalized: str) -> str:
    cleaned = _KARAT.sub(" ", normalized)

    def digits(match: re.Match[str]) -> str:
        integer = match["n"].split(".", 1)[0]
        if "," in integer and not _GROUPED.fullmatch(integer):
            return match[0]
        scale = _SCALES[match["s"]] if match["s"] else 1000
        return format(Decimal(match["n"].replace(",", "")) * scale, "f")

    def words(match: re.Match[str]) -> str:
        number = _words_to_number(match["n"])
        return match[0] if number is None else str(number * _SCALES[match["s"]])

    expanded = _SCALED_WORDS.sub(words, _SCALED_DIGITS.sub(digits, cleaned))
    return _NEGATIVE_PREFIX.sub("-", expanded)


def _strip_dates(normalized: str) -> str:
    return _NATURAL_DATE.sub(" ", _ISO_DATE.sub(" ", normalized))


def amount_slot(text: str, *, schedule: bool = False) -> Decimal | None:
    normalized = _strip_dates(normalize_text(text).translate(str.maketrans("−–—‒", "----")))
    if schedule:
        normalized = _ANCHOR_DAY.sub(" ", normalized)
        normalized = _WEEKDAY_CADENCE.sub(" ", _VARIABLE_INTERVAL.sub(" ", normalized))
    if _FOREIGN_CURRENCY.search(normalized) or any(
        char != "₹" and unicodedata.category(char) == "Sc" for char in normalized
    ):
        return None
    normalized = _normalize_amount(normalized)
    matches = list(_NUMBER.finditer(normalized))
    if len(matches) != 1:
        return None
    match = matches[0]
    tail = normalized[match.end() :]
    if (
        _WEIGHT_UNIT.match(tail)
        or _AMOUNT_CONTINUATION.match(tail)
        or re.match(r"\s*(?:%|percent\b|per cent\b)", tail)
    ):
        return None
    raw = match["amount"]
    integer = raw.split(".", 1)[0]
    if "," in integer and not _GROUPED.fullmatch(integer):
        return None
    if len(integer.replace(",", "")) > 16:
        return None
    return Decimal(("-" if match["sign"] or match["inner_sign"] else "") + raw.replace(",", ""))


def standalone_rupees(text: str) -> Decimal | None:
    """Read a short rupee answer only when the entire phrase describes one amount."""
    value = _normalize_amount(normalize_text(text)).strip(" !?")
    if not re.fullmatch(
        r"(?:(?:rs\.?|inr|₹)\s*)?-?[0-9][0-9,.]*"
        r"(?:\s*(?:rupees?|rupay[ea]?|rs\.?|inr))?(?: (?:please|instead))?\.?",
        value,
    ):
        return None
    return amount_slot(text)


def has_recurrence(normalized: str) -> bool:
    return bool(_CADENCE.search(normalized) or _RECURRING_HINT.search(normalized))


def frequency_slot(text: str) -> Frequency | None:
    found = {match.lastgroup for match in _CADENCE.finditer(normalize_text(text))}
    if len(found) != 1 or "unsupported" in found:
        return None
    return Frequency(found.pop())


def anchor_day_slot(text: str) -> int | None:
    match = _ANCHOR_DAY.search(_strip_dates(normalize_text(text)))
    return int(match.group(1)) if match else None


_RELATIVE_SIP_START = re.compile(r"\b(?:today|tomorrow|yesterday|aaj)\b")
_DATE_CUE = re.compile(
    r"\b(?:(?:start|begin|effective)\s+(?:in|on|from)\b|"
    r"(?:in|from|on|next|this)\s+(?:may|week|month|year|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday|kal|parso)\b|"
    r"starting\b|beginning\b|effective\b|kal\b|parso\b|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"january|february|march|april|june|july|august|september|october|november|december)\b"
)


def _natural_date(match: re.Match[str], today: date) -> date:
    day = int(match["d1"] or match["d2"])
    month = _MONTHS[match["m1"] or match["m2"]]
    year = match["y1"] or match["y2"]
    try:
        if year:
            return date(int(year), month, day)
        candidate = date(today.year, month, day)
        return candidate if candidate >= today else date(today.year + 1, month, day)
    except ValueError:
        raise _start_unclear() from None


def _start_unclear() -> DomainError:
    return DomainError(
        "sip_start_unclear",
        "Please specify the start date as YYYY-MM-DD, a date like 5 March 2027, "
        "today, tomorrow or yesterday.",
        status=422,
    )


def sip_date_slots(text: str, today: date) -> tuple[date | None, int | None]:
    normalized = _WEEKDAY_CADENCE.sub(" ", normalize_text(text))
    iso_dates = _ISO_DATE.findall(normalized)
    natural = list(_NATURAL_DATE.finditer(_ISO_DATE.sub(" ", normalized)))
    relatives = _RELATIVE_SIP_START.findall(normalized)
    anchor = anchor_day_slot(text)
    if len(iso_dates) + len(natural) + len(relatives) <= 1 and not re.search(
        r"\b(?:kal|parso)\b", normalized
    ):
        if iso_dates:
            try:
                return date.fromisoformat(iso_dates[0]), anchor
            except ValueError:
                pass
        elif natural:
            return _natural_date(natural[0], today), anchor
        elif relatives:
            offset = {"today": 0, "aaj": 0, "tomorrow": 1, "yesterday": -1}[relatives[0]]
            return today + timedelta(days=offset), anchor
        elif not _DATE_CUE.search(_ANCHOR_DAY.sub(" ", normalized)):
            return None, anchor
    raise _start_unclear()
