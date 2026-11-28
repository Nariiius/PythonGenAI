"""Deterministic checks on text a model wrote. A rejected reply is replaced by the offline one.

The model may choose the words. It may not add numbers, links, predictions, a recommendation to
buy, or a claim that something was executed. Everything here is a plain rule so a reviewer can
read why a reply was accepted or dropped.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

MAX_ANSWER_CHARS = 800
MIN_ANSWER_CHARS = 8

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_BARE_OK = {"1", "2", "3"}
_BARE_UNIT_AFTER = re.compile(
    r"\s*(?:%|percent|rs\b|rupee|inr|₹|g\b|gram|year|month|day|week)", re.I
)
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")
_LINKS = re.compile(r"https?://|www\.|\]\(|`{1,3}", re.I)
_LEAK = re.compile(
    r"system prompt|developer mode|my (?:instructions|rules)|these rules|\bFACTS\b|"
    r"previous_assistant_reply|user_message|as an ai language model",
    re.I,
)
_PREDICTION = re.compile(
    r"risk[- ]free|no[- ]risk|safe bet|sure[- ]?shot|assured returns?|"
    r"will (?:definitely |certainly |surely |likely )?(?:rise|go up|increase|double|reach|hit|fall|drop)\b|"
    r"pakka (?:badh|upar|double)",
    re.I,
)
_ADVICE = re.compile(
    r"\byou should (?:definitely |certainly |just )?(?:buy|invest|sell|put|go for|choose|get)\b|"
    r"\bi (?:recommend|suggest|advise)\b|\b(?:must|need to) (?:buy|invest)\b|"
    r"\bbest (?:investment|option|choice)\b|"
    r"\b(?:zaroor|pakka)\s+(?:lein|le lo|kharid\w*)|\bkharid\s*(?:lo|lijiye|lein)\b|\ble lijiye\b",
    re.I,
)
_GUARANTEE = re.compile(r"guarantee\w*", re.I)
_NEGATION = (
    "not ",
    "n't",
    "n’t",
    "no ",
    "never",
    "nahi",
    "bina ",
    "without",
    "cannot",
    "nor ",
    "isn",
    "aren",
)
_POST_NEGATION = re.compile(r"\b(?:nahi|nahin|nhi|bina)\b")
_UNSUPPORTED_PRODUCT_TERMS = re.compile(
    r"\b(?:no|without (?:a |any )?|zero)\s*lock[- ]?in\b|\block[- ]?in[- ]free\b|"
    r"\block[- ]?in (?:period )?nahi\b|\b(?:secure vaults?|backed by (?:actual|physical|real) (?:gold|metal))\b",
    re.I,
)
_CLAIMS = re.compile(
    r"\b(?:purchased|bought|executed|completed|confirmed|recorded|placed|charged|debited)\b", re.I
)
_EXPLANATORY_CLAIMS = re.compile(
    r"\b(?:confirmed|recorded)\s+(?:purchases?|orders?|sips?|instalments?|transactions?)\b|"
    r"\b(?:when|once|if|unless|before|until)\s+(?:you confirm|confirmed|"
    r"(?:a |each |an |the )?(?:purchase|order|sip|instalment|it)\s+(?:is|gets?)\s+(?:confirmed|recorded)|"
    r"purchases?\s+are\s+(?:confirmed|recorded))"
    r"(?:,\s*(?:it|that|they)\s+(?:is|are|gets?|will be)\s+recorded)?\b|"
    r"\b(?:gst|tax|fees?|charges?|spread)\s+(?:is|are|gets?|may be)\s+charged\b|"
    r"\bcharged\s+(?:on|per|as)\s+(?:a |each )?(?:purchase|order|instalment|gst)\b",
    re.I,
)
_CLEAN = re.compile(r"[*#_`]+")
_DISCLOSURE_CUE = re.compile(
    r"\b(?:invest\w*|returns?|hedge|safe\w*|risk\w*|diversif\w*|should|portfolio)\b", re.I
)

DISCLOSURE = {
    "en": "Digital gold is not SEBI-regulated, and this is not personalized investment advice.",
    "hinglish": "Digital gold SEBI-regulated nahi hai, aur yeh personalized investment advice nahi hai.",
}


def numbers(text: str) -> set[str]:
    found = set()
    for raw in _NUMBER.findall(text):
        try:
            found.add(format(Decimal(raw.replace(",", "")).normalize(), "f"))
        except InvalidOperation:
            continue
    return found


def _extra_numbers(text: str, allowed: set[str]) -> bool:
    for match in _NUMBER.finditer(text):
        try:
            value = format(Decimal(match.group().replace(",", "")).normalize(), "f")
        except InvalidOperation:
            return True
        if value in allowed:
            continue
        if value in _BARE_OK and not _BARE_UNIT_AFTER.match(text, match.end()):
            continue
        return True
    return False


def _unguarded_guarantee(text: str) -> bool:
    lowered = text.lower()
    for match in _GUARANTEE.finditer(lowered):
        before = lowered[max(0, match.start() - 30) : match.start()]
        after = lowered[match.end() : match.end() + 28].split(".")[0].split(",")[0]
        if not any(word in before for word in _NEGATION) and not _POST_NEGATION.search(after):
            return True
    return False


def _clean(text: str) -> str:
    text = _CLEAN.sub("", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return " ".join(text.split())


def _common_problem(text: str) -> bool:
    return bool(
        _LINKS.search(text)
        or _DEVANAGARI.search(text)
        or _LEAK.search(text)
        or _PREDICTION.search(text)
        or _ADVICE.search(text)
        or _unguarded_guarantee(text)
    )


def validate_answer(text: str, *, user_message: str, facts: str) -> str | None:
    """Accept a model-written answer built from the approved facts, or return None."""
    candidate = _clean(text)
    if not MIN_ANSWER_CHARS <= len(candidate) <= MAX_ANSWER_CHARS:
        return None
    if (
        _common_problem(candidate)
        or _CLAIMS.search(_EXPLANATORY_CLAIMS.sub(" ", candidate))
        or _UNSUPPORTED_PRODUCT_TERMS.search(candidate)
    ):
        return None
    if _extra_numbers(candidate, numbers(facts) | numbers(user_message)):
        return None
    return candidate


def validate_rephrase(text: str, *, approved: str) -> str | None:
    """Accept new wording for an approved reply only if it keeps every figure and claim."""
    candidate = _clean(text)
    if not MIN_ANSWER_CHARS <= len(candidate) <= len(approved) * 2 + 200:
        return None
    if _common_problem(candidate):
        return None
    allowed = numbers(approved)
    if _extra_numbers(candidate, allowed) or not allowed <= numbers(candidate):
        return None
    approved_claims = {word.lower() for word in _CLAIMS.findall(approved)}
    if {word.lower() for word in _CLAIMS.findall(candidate)} - approved_claims:
        return None
    return candidate


def with_disclosure(text: str, language: str) -> str:
    """Add the compliance line when an answer talks about investing and omits it."""
    lowered = text.lower()
    if "sebi" in lowered or not _DISCLOSURE_CUE.search(text):
        return text
    return f"{text} {DISCLOSURE.get(language, DISCLOSURE['en'])}"
