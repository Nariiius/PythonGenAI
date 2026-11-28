"""Bounded, owner-scoped conversation context for explicit follow-up choices."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from ..domain.clock import utc_now_iso
from ..domain.money import parse_amount
from ..domain.types import DomainError, DraftTurn, Frequency, Intent, Language
from .guardrails import normalize_text
from .router import RouteDecision, is_sip_question
from .slots import (
    amount_slot,
    anchor_day_slot,
    frequency_slot,
    has_recurrence,
    sip_date_slots,
    standalone_rupees,
)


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
    turn = json.loads(row["response_json"])
    choice = turn.get("follow_up", {})
    for key in ("comparison_topic", "discussion"):
        if key in turn:
            choice[key] = turn[key]
    return row["turn_id"], choice


def read_last_reply(
    conn, user_id: str, conversation_id: str, now: datetime
) -> tuple[str, str] | None:
    """The last reply and its intent, for follow-ups like "why?". Document replies are skipped."""
    row = conn.execute(
        """SELECT intent,response_json FROM turns
           WHERE owner_user_id=? AND conversation_id=? AND created_at>=?
             AND NOT EXISTS (SELECT 1 FROM turn_documents td WHERE td.turn_id=turns.turn_id)
           ORDER BY created_at DESC,rowid DESC LIMIT 1""",
        (user_id, conversation_id, utc_now_iso(now - timedelta(minutes=30))),
    ).fetchone()
    if row is None:
        return None
    reply = json.loads(row["response_json"]).get("reply")
    return (reply[:600], row["intent"]) if isinstance(reply, str) else None


_AMEND = re.compile(
    r"^(?:(?:ok|okay|no|actually|sorry|wait|hmm|well|then)[, ]+)*(?:make (?:it|that|this)|"
    r"change (?:it |that |this |(?:the )?(?:amount|frequency|cadence|schedule|date|start date) )?to|"
    r"update (?:it |that |this |(?:the )?(?:amount|frequency|cadence|schedule|date|start date) )?to|"
    r"switch (?:it |that |this )?to|how about|what about|let'?s do|lets do|go ahead with|proceed with|do|instead)\b"
)


def read_last_proposal(conn, user_id: str, conversation_id: str, now: datetime) -> dict | None:
    """Find the latest quote or proposal the buyer can still refer to."""
    row = conn.execute(
        """SELECT t.response_json, p.expires_at, p.confirmed_at, p.revoked_at FROM turns t
           LEFT JOIN proposals p ON p.proposal_id=json_extract(t.response_json,'$.proposal.proposal_id')
                                 AND p.owner_user_id=t.owner_user_id
           WHERE t.owner_user_id=? AND t.conversation_id=?
             AND (p.proposal_id IS NOT NULL OR
                  (t.created_at>=? AND json_type(t.response_json,'$.quote')='object'))
           ORDER BY t.created_at DESC,t.rowid DESC LIMIT 1""",
        (user_id, conversation_id, utc_now_iso(now - timedelta(minutes=10))),
    ).fetchone()
    if row is None:
        return None
    turn = json.loads(row["response_json"])
    if turn.get("quote"):
        return {"kind": "quote", "breakdown": turn["quote"]}
    if row["confirmed_at"] or row["revoked_at"] or row["expires_at"] <= utc_now_iso(now):
        return None
    return turn["proposal"]


def revoke_proposal(conn, user_id: str, proposal_id: str, now: datetime) -> None:
    stamp = utc_now_iso(now)
    updated = conn.execute(
        """UPDATE proposals SET revoked_at=?
           WHERE proposal_id=? AND owner_user_id=? AND confirmed_at IS NULL
             AND revoked_at IS NULL AND expires_at>?""",
        (stamp, proposal_id, user_id, stamp),
    )
    if updated.rowcount != 1:
        raise DomainError(
            "proposal_changed",
            "The original proposal is no longer pending. Check your Ledger or SIPs before retrying.",
        )


_QUOTE_TAX = re.compile(
    r"(?:(?:and |so )?(?:how much (?:is |was |of (?:that|it) is )?|what about |what(?: is|'s) |"
    r"is |does (?:that|it) include )?(?:the )?(?:3\s*% )?(?:gst|tax))"
    r"(?: (?:is |was )?(?:on (?:that|it|this)|in (?:that|this)|included|extra))?[?.!]*|"
    r"(?:aur |toh )?(?:isme |usme )?(?:gst|tax) kitna(?: hai| lagta hai| lagega)?[?.!]*"
)


def amend_decision(decision: RouteDecision, text: str, proposal: dict | None) -> RouteDecision:
    """Turn "make it 2500" or SIP schedule changes after a proposal into a fresh proposal."""
    sip_amendable = (
        decision.intent == Intent.SIP_INTENT and decision.amount is None and decision.note is None
    )
    if (
        proposal is None
        or decision.security_event
        or (
            decision.intent
            not in {Intent.OFF_TOPIC, Intent.GOLD_QA, Intent.PRICE_QUOTE, Intent.CLARIFY}
            and not sip_amendable
        )
        or decision.document_query
    ):
        return decision
    normalized = normalize_text(text)
    alternatives = re.fullmatch(
        r"(?:would you (?:use|choose)|should i (?:use|choose|spend)|how about|what about) "
        r"(.+?) or (.+?)\??",
        normalized,
    )
    if alternatives and all(standalone_rupees(part) is not None for part in alternatives.groups()):
        return replace(decision, intent=Intent.CLARIFY, note="compare_budgets")
    if proposal.get("breakdown") and _QUOTE_TAX.fullmatch(normalized):
        return replace(decision, intent=Intent.GOLD_QA, note="quote_tax")
    match = _AMEND.match(normalized)
    if match:
        amount = standalone_rupees(match.string[match.end() :])
        if amount is not None:
            frequency = None
            if proposal["kind"] == "quote":
                intent = Intent.PRICE_QUOTE
            elif proposal["kind"] == "purchase":
                intent = Intent.BUY_INTENT
            else:
                intent, frequency = Intent.SIP_INTENT, Frequency(proposal["frequency"])
            return replace(
                decision, intent=intent, amount=amount, frequency=frequency, note="revised_amount"
            )
    if proposal["kind"] == "sip":
        sip_amount = Decimal(proposal["total_inr"])
        sip_freq = Frequency(proposal["frequency"])
        tail = match.string[match.end() :].strip() if match else normalized
        if (
            has_recurrence(tail)
            and amount_slot(text, schedule=True) is None
            and anchor_day_slot(text) is None
            and (
                match
                or re.fullmatch(
                    r"(?:(?:daily|weekly|monthly)(?: instead| please)?|switch to (?:daily|weekly|monthly))",
                    normalized,
                )
            )
        ):
            return replace(
                decision,
                intent=Intent.SIP_INTENT,
                amount=sip_amount,
                frequency=frequency_slot(tail),
                note="revised_sip",
            )
        if (
            re.match(
                r"^(?:start(?:ing)?|begin(?:ning)?|effective|from|on|anchor(?:ed)?)\b", normalized
            )
            and amount_slot(text, schedule=True) is None
        ):
            has_date = anchor_day_slot(text) is not None
            if not has_date:
                try:
                    req_date, req_anchor = sip_date_slots(text, date(2026, 1, 1))
                    has_date = req_date is not None or req_anchor is not None
                except DomainError:
                    has_date = True
            if has_date:
                new_freq = frequency_slot(text) if has_recurrence(normalized) else sip_freq
                return replace(
                    decision,
                    intent=Intent.SIP_INTENT,
                    amount=sip_amount,
                    frequency=new_freq,
                    note="revised_schedule",
                )
    return decision


_FOLLOW_UP = re.compile(
    r"^(?:(?:ok(?:ay)?|and|but|so|hmm|well|then|can you|could you|please)[, ]+)*(?:why\b|how come|how so|explain|elaborate|"
    r"tell me more|more (?:details|info)|what do you mean|simpl|in (?:hinglish|english|hindi)\b|"
    r"briefly|short(?:er)? (?:answer|version)|in short|tl;?dr|give (?:me )?an example|for example)"
)


_PASS_ON_OFFER = re.compile(
    r"(?:no|nah|nope|no thanks|not now|maybe later|nahi|rehne do)"
    r"(?:[, .]+(?:thanks|thank you|i(?:'ll|’ll| will) (?:pass|stick (?:to|with) (?:a |the )?"
    r"(?:one[- ]off|one[- ]time)(?: (?:quote|purchase))?)|just (?:browsing|looking)))*"
    r"(?: for now)?[.! ]*"
)


def follow_up_decision(
    decision: RouteDecision, text: str, last_reply: tuple[str, str] | None, previous: dict
) -> RouteDecision:
    """Short follow-ups such as "why?" continue the last gold answer instead of being declined."""
    normalized = normalize_text(text)
    if previous.get("comparison_topic") and (
        requested_chat_language(text)
        or re.fullmatch(
            r"(?:can you )?(?:explain (?:that|the difference) in simple terms|simplify that)[?.!]*",
            normalized,
        )
    ):
        return replace(
            decision, intent=Intent.GOLD_QA, comparison=True, note=previous["comparison_topic"]
        )
    if (
        decision.intent == Intent.GOLD_QA
        and not decision.document_query
        and not decision.note
        and last_reply
        and last_reply[1] == Intent.GOLD_QA.value
        and re.fullmatch(
            r"(?:and |so )?would (?:an? )?(?:fd|fixed deposit) be different[?.!]*", normalized
        )
    ):
        return replace(decision, comparison=True, note="fd_comparison")
    if previous.get("kind") == "monthly_preview" and _PASS_ON_OFFER.fullmatch(normalized):
        return replace(decision, intent=Intent.CLARIFY, note="nevermind")
    if (
        decision.intent == Intent.OFF_TOPIC
        and not decision.note
        and last_reply is not None
        and (last_reply[1] == Intent.SIP_INTENT.value or previous.get("discussion") == "sip")
        and is_sip_question(normalized)
        and re.search(r"\b(?:stop|paus\w*|skip|miss|cancel|afford|break|resum\w*)\b", normalized)
    ):
        return replace(decision, intent=Intent.GOLD_QA, note="sip_schedule_explanation")
    if decision.intent == Intent.OFF_TOPIC and not decision.note and last_reply:
        on_gold = last_reply[1] in {Intent.GOLD_QA.value, Intent.PRICE_QUOTE.value}
        if on_gold and re.search(
            r"\b(?:lose money|losses|costs?|make money|need this money)\b", normalized
        ):
            return replace(decision, intent=Intent.GOLD_QA, note="gold_follow_up")
    if (
        decision.intent == Intent.OFF_TOPIC
        and decision.note is None
        and decision.security_event is None
        and last_reply is not None
        and last_reply[1] != Intent.OFF_TOPIC.value
        and (_FOLLOW_UP.search(normalized) or requested_chat_language(text) is not None)
    ):
        return replace(decision, intent=Intent.GOLD_QA)
    return decision


def requested_chat_language(text: str) -> Language | None:
    normalized = normalize_text(text)
    match = re.fullmatch(
        r"(?:(?:actually|ok|okay|wait|sorry|please|can you|could you|now)[, ]+)*"
        r"(?:(?:reply|answer|talk|speak|respond|say (?:that|it)|continue|switch|write) )?"
        r"(?:in |to )?(english|hinglish)(?: please)?[.?!]*|"
        r"(english|hinglish) (?:mein|me) (?:bolo|bol|batana|batao|jawab do|reply karo)(?: please)?[.?!]*",
        normalized,
    )
    if not match:
        return None
    picked = match[1] or match[2]
    return Language.EN if picked == "english" else Language.HINGLISH


def read_chat_language(conn, user_id, conversation_id, now) -> Language | None:
    row = conn.execute(
        """SELECT json_extract(t.response_json,'$.requested_language') FROM turns t
           JOIN conversations c USING (conversation_id)
           WHERE t.owner_user_id=? AND c.owner_user_id=t.owner_user_id AND c.expires_at>?
             AND ((? IS NULL AND c.is_default=1) OR c.conversation_id=?)
             AND json_extract(t.response_json,'$.requested_language') IS NOT NULL
           ORDER BY t.created_at DESC,t.rowid DESC LIMIT 1""",
        (user_id, utc_now_iso(now), conversation_id, conversation_id),
    ).fetchone()
    return Language(row[0]) if row else None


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


_PREVIEW_YES = re.compile(
    r"(?:(?:yes|yeah|yep|sure|okay|ok|haan|han|sounds good|theek hai)(?: please)?(?: |$))?"
    r"(?:(?:please )?(?:show me|let's see|let me see|dikh[aā]o|dikha do)"
    r"(?: (?:that|it|the schedule|the monthly (?:one|plan|version)|please))?)?"
)
_QUOTE_ONLY = re.compile(
    r"\b(?:just (?:browsing|looking|curious|the (?:quote|price|numbers))|no thanks|"
    r"one[- ]time only|one[- ]off only|no (?:sip|plan|offers)|don't (?:sell|pitch)|sirf)\b"
)


def monthly_preview_offer(
    conn, user_id, conversation_id, draft: DraftTurn, text: str
) -> dict | None:
    if (
        draft.quote is None
        or draft.price is None
        or draft.price.price_source != "configured"
        or _QUOTE_ONLY.search(normalize_text(text))
    ):
        return None
    already_offered = conn.execute(
        """SELECT 1 FROM turns WHERE owner_user_id=? AND conversation_id=?
           AND json_extract(response_json,'$.follow_up.kind')='monthly_preview' LIMIT 1""",
        (user_id, conversation_id),
    ).fetchone()
    if already_offered:
        return None
    return {
        "kind": "monthly_preview",
        "amount_inr": format(draft.quote.total_inr, ".2f"),
        "language": draft.language.value,
    }


def _selection(text: str) -> tuple[str, Intent, Frequency | None] | None:
    choice = normalize_text(text).strip(".! ")
    cadence = re.search(r" (daily|weekly|monthly)$", choice)
    amount_text = choice[: cadence.start()] if cadence else choice
    if standalone_rupees(amount_text) is not None:
        return "amount_reply", Intent.CLARIFY, Frequency(cadence[1]) if cadence else None
    assent = " ".join(re.findall(r"[\w']+", choice))
    if assent and _PREVIEW_YES.fullmatch(assent):
        return "monthly_preview", Intent.SIP_INTENT, Frequency.MONTHLY
    if choice in {
        "one-time purchase",
        "one-time purchase quote",
        "one time purchase",
        "one-time quote",
    }:
        return "investment_options", Intent.BUY_INTENT, None
    if choice in {"gold overview", "overview", "gold overview please"}:
        return "investment_options", Intent.GOLD_QA, None
    if re.fullmatch(r"(?:a )?(?:(?:daily|weekly|monthly) )?sip(?: plan)?", choice):
        return "investment_options", Intent.SIP_INTENT, frequency_slot(choice)
    if choice in {item.value for item in Frequency}:
        return "sip_frequency", Intent.SIP_INTENT, Frequency(choice)
    return None


def latest_offer_id(
    conn, user_id: str, conversation_id: str | None, now: datetime, text: str
) -> str:
    selected = _selection(text)
    tax = bool(_QUOTE_TAX.fullmatch(normalize_text(text)))
    if selected is None and not tax:
        return ""
    row = conn.execute(
        """SELECT t.turn_id FROM turns t JOIN conversations c USING (conversation_id)
           WHERE t.owner_user_id=? AND c.owner_user_id=t.owner_user_id AND c.expires_at>?
             AND ((? IS NULL AND c.is_default=1) OR c.conversation_id=?)
             AND t.created_at>=? AND (json_extract(t.response_json,'$.follow_up.kind')=?
                 OR (? AND (json_type(t.response_json,'$.quote')='object'
                            OR json_type(t.response_json,'$.proposal')='object')))
           ORDER BY t.created_at DESC,t.rowid DESC LIMIT 1""",
        (
            user_id,
            utc_now_iso(now),
            conversation_id,
            conversation_id,
            utc_now_iso(now - timedelta(minutes=10 if tax else 6)),
            selected[0] if selected else None,
            tax,
        ),
    ).fetchone()
    return row["turn_id"] if row else ""


def resolve_choice(decision: RouteDecision, text: str, previous: dict) -> RouteDecision:
    selected = _selection(text)
    if selected is None or selected[0] != previous.get("kind"):
        return decision
    _, intent, cadence = selected
    if previous["kind"] == "amount_reply":
        intent = Intent(previous["intent"])
        if cadence and intent != Intent.SIP_INTENT:
            return decision
        amount = standalone_rupees(
            re.sub(r" (?:daily|weekly|monthly)$", "", normalize_text(text).strip(".! "))
        )
        if cadence is None and previous.get("frequency"):
            cadence = Frequency(previous["frequency"])
        return replace(
            decision,
            intent=intent,
            amount=amount,
            frequency=cadence,
            language=Language(previous["language"]),
            note="details_supplied",
        )
    amount = None if intent == Intent.GOLD_QA else Decimal(previous["amount_inr"])
    if previous["kind"] == "monthly_preview":
        return replace(
            decision,
            intent=intent,
            amount=amount,
            frequency=cadence,
            language=Language(previous["language"]),
            note="monthly_preview",
        )
    language = Language(previous.get("language", decision.language))
    return replace(decision, intent=intent, amount=amount, frequency=cadence, language=language)


def next_choice(settings, decision: RouteDecision) -> dict | None:
    if decision.note == "compare_budgets":
        return {"kind": "amount_reply", "intent": Intent.PRICE_QUOTE, "language": decision.language}
    if decision.amount is None and decision.intent in {Intent.BUY_INTENT, Intent.SIP_INTENT}:
        return {
            "kind": "amount_reply",
            "intent": decision.intent.value,
            "frequency": decision.frequency,
            "language": decision.language.value,
        }
    if decision.amount is None:
        return None
    if decision.intent == Intent.CLARIFY:
        kind = "investment_options"
    elif decision.intent == Intent.SIP_INTENT and decision.frequency is None:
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
    return {"kind": kind, "amount_inr": format(amount, ".2f"), "language": decision.language.value}
