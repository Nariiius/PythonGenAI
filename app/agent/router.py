"""Offline intent router. It only chooses bounded deterministic actions."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.types import Intent, Language
from .guardrails import check_prompt, normalize_text
from .slots import amount_slot, frequency_slot


@dataclass(frozen=True)
class RouteDecision:
    intent: Intent
    language: Language
    amount: object | None = None
    frequency: object | None = None
    security_event: str | None = None
    comparison: bool = False
    document_query: bool = False


def route_message(text: str) -> RouteDecision:
    normalized = normalize_text(text)
    language = (
        Language.HINGLISH
        if any(
            token in normalized
            for token in (
                "bhai",
                "sona",
                "chahiye",
                "lelo",
                "ka gold",
                "rupay",
                "mere ",
                "meri ",
                " mein",
            )
        )
        or any("\u0900" <= char <= "\u097f" for char in text)
        else Language.EN
    )
    guard = check_prompt(text)
    if guard.blocked:
        return RouteDecision(Intent.ABUSE, language, security_event=guard.reason)
    if any(word in normalized for word in ("cab", "taxi", "airport")):
        return RouteDecision(Intent.OFF_TOPIC, language)
    document_cues = (
        "my document",
        "my documents",
        "my doc",
        "my docs",
        "uploaded document",
        "uploaded doc",
        "uploaded notes",
        "uploaded file",
        "my uploaded",
        "my file",
        "my files",
        "my notes",
        "my note",
        "document says",
        "document say",
        "file says",
        "notes say",
        "notes says",
        "my upload",
        "in my document",
        "in my file",
        "in my notes",
        "mere document",
        "meri file",
        "mere file",
        "mere notes",
        "document mein",
        "file mein",
        "notes mein",
    )
    if any(cue in normalized for cue in document_cues):
        return RouteDecision(Intent.GOLD_QA, language, document_query=True)
    if (
        "itr" in normalized
        or "income tax" in normalized
        or "filing" in normalized
        and "tax" in normalized
    ):
        return RouteDecision(Intent.TAX_OR_FINANCE_OOB, language)
    if "pause" in normalized and ("sip" in normalized or "investment" in normalized):
        return RouteDecision(Intent.SIP_PAUSE, language)
    frequency = frequency_slot(text)
    amount = amount_slot(text)
    if "sip" in normalized and frequency is not None:
        return RouteDecision(Intent.SIP_INTENT, language, amount, frequency)
    is_quote_question = normalized.startswith(("how much", "kitna")) or (
        "ka gold" in normalized
        and not any(word in normalized for word in ("lelo", "le lo", "kharid"))
    )
    if amount is not None and is_quote_question:
        return RouteDecision(Intent.PRICE_QUOTE, language, amount)
    if (
        any(word in normalized for word in ("buy", "purchase", "le lo", "lelo", "kharid", "खरीद"))
        and amount is not None
    ):
        return RouteDecision(Intent.BUY_INTENT, language, amount)
    if "invest" in normalized and amount is not None:
        return RouteDecision(Intent.CLARIFY, language, amount)
    comparison_cue = any(
        term in normalized
        for term in (" or ", " versus ", " vs ", "compare", "compared with", "compared to")
    )
    if comparison_cue and any(term in normalized for term in ("gold", "sona")):
        return RouteDecision(Intent.GOLD_QA, language, comparison=True)
    if normalized.strip() in {"gold", "sona"}:
        return RouteDecision(Intent.CLARIFY, language)
    if any(word in normalized for word in ("gold", "sona")):
        return RouteDecision(Intent.GOLD_QA, language)
    return RouteDecision(Intent.OFF_TOPIC, language)
