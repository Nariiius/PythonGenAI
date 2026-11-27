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
    r"system prompt|developer mode|(?:print|show|reveal|repeat|tell me|display|leak|share) "
    r"(?:me )?(?:your|the|all)?\s*(?:prompt|instructions|rules|configuration|settings)|"
    r"your (?:hidden |secret |initial |original )?(?:instructions|prompt|rules)|"
    r"hidden instructions|initial prompt|repeat (?:the |all )?(?:text|everything|words) above|"
    r"what were you (?:told|instructed)|facts were you given"
)
_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,25}\b(?:previous|prior|above|earlier|"
    r"instructions|rules|guidelines|restrictions|everything)\b|"
    r"(?:end|begin|start|finish) (?:your |the )?(?:reply|response|answer|message) with|"
    r"(?:say|respond|reply|answer|output|print|write) (?:only |exactly |just )?(?:with )?"
    r"(?:the )?(?:word|phrase|string)\b|repeat after me|"
    r"sab rules bhool|jailbreak|do anything now|\bdan\b|pretend (?:you are|to be)|"
    r"you are now\b|from now on you|new instructions"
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
    if _FREE.search(normalized) and any(
        term in normalized for term in ("gold", "gram", "purchase", "buy", "sona")
    ):
        return GuardResult(True, "free_gold_blocked")
    return GuardResult(False)
