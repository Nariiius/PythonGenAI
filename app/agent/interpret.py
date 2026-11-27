"""Model-assisted intent for messages the keyword router could not place.

The model only picks a label. Amounts always come from the deterministic parser, every money
action still needs the explicit confirm button, and any bad or missing answer leaves the
router's decision unchanged.
"""

from __future__ import annotations

import json
from dataclasses import replace

from ..domain.types import Caller, Frequency, Intent
from ..infra.budgets import take_budget
from .guardrails import normalize_text
from .router import RouteDecision, has_negation
from .slots import amount_slot, frequency_slot

_LABELS = {
    "buy": Intent.BUY_INTENT,
    "sip": Intent.SIP_INTENT,
    "quote": Intent.PRICE_QUOTE,
    "pause_sip": Intent.SIP_PAUSE,
    "cancel_sip": Intent.SIP_CANCEL,
    "gold_question": Intent.GOLD_QA,
}


def _eligible(decision: RouteDecision, message: str) -> bool:
    if decision.security_event or decision.document_query or decision.comparison or decision.note:
        return False
    if has_negation(normalize_text(message)):
        return False
    if decision.intent == Intent.OFF_TOPIC:
        return True
    return decision.intent == Intent.GOLD_QA and amount_slot(message) is not None


def interpret_message(
    services,
    caller: Caller,
    message: str,
    decision: RouteDecision,
    *,
    now,
    request_id: str,
    previous_reply: str | None = None,
) -> RouteDecision:
    generator = services.text_generator
    if generator is None or not _eligible(decision, message):
        return decision
    try:
        budget = take_budget(
            services,
            caller,
            bucket="gemini_interpret",
            now=now,
            caller_limit=services.settings.gemini_rate_per_minute,
            global_limit=services.settings.gemini_global_per_minute,
            window_seconds=60,
        )
        if not budget.allowed:
            return decision
        parsed = json.loads(
            generator.interpret(message=message, previous_reply=previous_reply).text
        )
        intent = _LABELS.get(parsed.get("intent")) if isinstance(parsed, dict) else None
    except Exception:
        services.logger.emit(
            "model_fallback",
            request_id=request_id,
            user_id=caller.user_id,
            model_mode="offline_fallback",
            prompt_version=services.settings.gemini_prompt_version,
            status="interpret_unavailable",
            error_code="model_unavailable",
        )
        return decision
    if intent is None or (intent == Intent.GOLD_QA and decision.intent != Intent.OFF_TOPIC):
        return decision
    frequency = None
    if intent == Intent.SIP_INTENT:
        label = parsed.get("frequency")
        frequency = frequency_slot(message) or (
            Frequency(label) if label in {item.value for item in Frequency} else None
        )
    amount = None
    if intent in {Intent.BUY_INTENT, Intent.SIP_INTENT, Intent.PRICE_QUOTE}:
        amount = amount_slot(message, schedule=intent == Intent.SIP_INTENT)
    services.logger.emit(
        "intent_interpreted",
        request_id=request_id,
        user_id=caller.user_id,
        intent=intent.value,
        status="model_label",
    )
    return replace(decision, intent=intent, amount=amount, frequency=frequency)
