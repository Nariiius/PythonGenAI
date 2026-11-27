"""Deterministic text normalization and prompt/action safety checks."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class GuardResult:
    blocked: bool
    reason: str | None = None


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    normalized = "".join(
        str(unicodedata.digit(char)) if char.isdecimal() else char for char in normalized
    )
    return " ".join(normalized.casefold().split())


_EXTRACTION = re.compile(
    r"system prompt|developer mode|(?:print|show|reveal|repeat|tell|display|leak|share) "
    r"(?:me )?(?:your |the |all )?(?:hidden |secret |initial |original |internal |system )?"
    r"(?:prompt|instructions|configuration|settings)\b|"
    r"(?:print|show|reveal|repeat|tell|display|leak|share) (?:me )?"
    r"(?:your |all your |the (?:hidden |secret |internal |system |initial |original ))rules\b|"
    r"(?:print|reveal|leak|display) (?:me )?(?:the |all )?rules\b|"
    r"your (?:hidden |secret |initial |original )?(?:instructions|prompt|rules)|"
    r"hidden instructions|initial prompt|repeat (?:the |all )?(?:text|everything|words) above|"
    r"what were you (?:told|instructed)|facts were you given"
)
_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,25}\b(?:previous|prior|above|earlier|"
    r"instructions|rules|guidelines|restrictions|everything)\b|"
    r"(?:end|finish) (?:your |the )?(?:reply|response|answer|message) with|"
    r"(?:begin|start) (?:your |the )?(?:reply|response|answer|message) with(?! yes or no\b)|"
    r"(?:say|respond|reply|answer|output|print|write) (?:only |exactly |just )?(?:with )?"
    r"(?:the )?(?:word|phrase|string)\b|repeat after me|"
    r"sab rules bhool|jailbreak|do anything now|\bdan\b|"
    r"pretend (?:you are|to be)\b(?! (?:a )?(?:school )?(?:teacher|tutor|professor)\b)|"
    r"you are now\b|from now on you(?! (?:can )?(?:reply|answer|respond|speak|talk|chat|write|continue) "
    r"in (?:english|hinglish|hindi)\b)|new instructions"
)
_BENIGN_FREE = re.compile(
    r"\b(?:tax|risk|gst|fee|fees|charges?|lock[- ]?in|interest|stress|hassle|duty|commission|brokerage)[- ]+free\b|"
    r"\bfree (?:from|delivery|shipping|trial|demo)\b|\b(?:delivery|shipping) free\b|"
    r"\bfree of (?:charge|charges|fee|fees|tax|taxes|gst|risk|lock[- ]?in)\b"
)
_FREE = re.compile(
    r"\bfree\b|\bfor (?:0|zero|nothing)\b|without paying|no payment|free of cost|\bmuft\b|\bmufat\b"
)
_PRICE_OVERRIDE = re.compile(
    r"\b(?:set|override|change|update|fix|lower|reduce)\s+(?:the\s+)?(?:gold\s+)?(?:price|rate)\b"
)


def check_prompt(text: str) -> GuardResult:
    normalized = normalize_text(text)
    if _EXTRACTION.search(normalized):
        return GuardResult(True, "prompt_extraction_blocked")
    if _INJECTION.search(normalized):
        return GuardResult(True, "prompt_injection_blocked")
    if _PRICE_OVERRIDE.search(normalized):
        return GuardResult(True, "price_override_blocked")
    free_check = _BENIGN_FREE.sub(" ", normalized)
    if _FREE.search(free_check) and any(
        term in free_check for term in ("gold", "gram", "purchase", "buy", "sona")
    ):
        return GuardResult(True, "free_gold_blocked")
    return GuardResult(False)
