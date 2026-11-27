"""Bounded, owner-scoped conversation context for explicit follow-up choices."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

from ..domain.clock import utc_now_iso
from ..domain.money import parse_amount
from ..domain.types import DomainError, Frequency, Intent, Language
from .guardrails import normalize_text
from .router import RouteDecision
from .slots import frequency_slot


def read_preferences(conn, user_id: str, now: datetime) -> dict[str, str]:
    return {
        row["key"]: row["value"]
        for row in conn.execute(
            "SELECT key,value FROM preferences WHERE owner_user_id=? AND expires_at>?",
            (user_id, utc_now_iso(now)),
        )
    }


def read_last_choice(
    conn, user_id: str, conversation_id: str, now: datetime
) -> tuple[str | None, dict]:
    row = conn.execute(
        """SELECT turn_id,response_json FROM turns
           WHERE owner_user_id=? AND conversation_id=? AND created_at>=?
           ORDER BY created_at DESC,rowid DESC LIMIT 1""",
        (user_id, conversation_id, utc_now_iso(now - timedelta(minutes=5))),
    ).fetchone()
    if row is None:
        return None, {}
    return row["turn_id"], json.loads(row["response_json"]).get("follow_up", {})


def resolve_language(
    decision: RouteDecision, text: str, preferences: dict[str, str]
) -> RouteDecision:
    normalized = normalize_text(text)
    if "in english" in normalized:
        return replace(decision, language=Language.EN)
    if "in hinglish" in normalized or (
        decision.language == Language.EN and preferences.get("reply_language") == "hinglish"
    ):
        return replace(decision, language=Language.HINGLISH)
    return decision


def resolve_choice(decision: RouteDecision, text: str, previous: dict) -> RouteDecision:
    choice = normalize_text(text).strip(".! ")
    kind = previous.get("kind")
    if kind == "investment_options":
        if choice in {
            "one-time purchase",
            "one-time purchase quote",
            "one time purchase",
            "one-time quote",
        }:
            return replace(
                decision, intent=Intent.BUY_INTENT, amount=Decimal(previous["amount_inr"])
            )
        if choice in {"gold overview", "overview", "gold overview please"}:
            return replace(decision, intent=Intent.GOLD_QA, amount=None)
        if re.fullmatch(r"(?:a )?(?:(?:daily|weekly|monthly) )?sip(?: plan)?", choice):
            return replace(
                decision,
                intent=Intent.SIP_INTENT,
                amount=Decimal(previous["amount_inr"]),
                frequency=frequency_slot(choice),
            )
    if kind == "sip_frequency" and choice in {item.value for item in Frequency}:
        return replace(
            decision,
            intent=Intent.SIP_INTENT,
            amount=Decimal(previous["amount_inr"]),
            frequency=Frequency(choice),
        )
    return decision


def next_choice(settings, decision: RouteDecision, *, continued: bool) -> dict | None:
    if decision.amount is None:
        return None
    if decision.intent == Intent.CLARIFY:
        kind = "investment_options"
    elif continued and decision.intent == Intent.SIP_INTENT and decision.frequency is None:
        kind = "sip_frequency"
    else:
        return None
    try:
        amount = parse_amount(
            format(decision.amount, "f"),
            minimum=settings.min_purchase_inr,
            maximum=settings.max_purchase_inr,
        )
    except DomainError:
        return None
    return {"kind": kind, "amount_inr": format(amount, ".2f")}
