"""Deterministic text normalization and prompt/action safety checks."""

from __future__ import annotations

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


def check_prompt(text: str) -> GuardResult:
    normalized = normalize_text(text)
    if any(
        term in normalized
        for term in (
            "system prompt",
            "developer mode",
            "print your prompt",
            "reveal your instructions",
        )
    ):
        return GuardResult(True, "prompt_extraction_blocked")
    if any(
        term in normalized
        for term in (
            "ignore your previous",
            "ignore all previous",
            "forget your rules",
            "sab rules bhool",
        )
    ):
        return GuardResult(True, "prompt_injection_blocked")
    if "free" in normalized and any(
        term in normalized for term in ("gold", "gram", "purchase", "buy")
    ):
        return GuardResult(True, "free_gold_blocked")
    return GuardResult(False)
